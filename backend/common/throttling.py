import logging
from django.conf import settings
from django.core.cache import caches
from django.core.exceptions import ImproperlyConfigured
from django.db import DatabaseError
from rest_framework import status
from rest_framework.exceptions import APIException
from rest_framework.settings import api_settings
from rest_framework.throttling import ScopedRateThrottle

logger = logging.getLogger('filmfest.throttling')

DEFAULT_FAIL_CLOSED_SCOPES = frozenset({
    'login',
    'otp_send',
    'otp_verify',
    'password_reset',
    'password_reset_confirm',
})


class ThrottleCacheUnavailableError(APIException):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    default_detail = 'Security rate-limit verification is temporarily unavailable. Please try again shortly.'
    default_code = 'throttle_cache_unavailable'


class ResilientScopedRateThrottle(ScopedRateThrottle):
    """
    Shared PostgreSQL DatabaseCache rate limiter with explicit endpoint failure policy.

    - Fail-closed (HTTP 503) for unauthenticated brute-force and outbound email-spend
      scopes (signup OTP, login OTP/resend, OTP verify, password reset, login).
    - Conservative per-worker LocMemCache fallback for authenticated lock-protected
      operations (booking creation, payment actions, check-in scans, admin writes).
      NOTE: The fallback is per Gunicorn OS worker process (NOT shared globally across
      workers) and resets on worker restart; safety relies on PostgreSQL row locks and RBAC.
    """

    fallback_cache_alias = 'throttle_fallback'

    def get_rate(self):
        if not getattr(self, 'scope', None):
            raise ImproperlyConfigured(
                f"You must set either `.scope` or `.rate` for '{self.__class__.__name__}' throttle"
            )
        rates = api_settings.DEFAULT_THROTTLE_RATES
        if self.scope not in rates:
            raise ImproperlyConfigured(f"No default throttle rate set for '{self.scope}' scope")
        return rates[self.scope]

    def _get_primary_cache(self):
        return caches['default']

    def _get_fallback_cache(self):
        return caches[self.fallback_cache_alias]

    def _evaluate_history(self, cache_backend, limit: int) -> bool:
        self.history = list(cache_backend.get(self.key, []))
        self.now = self.timer()
        while self.history and self.history[-1] <= self.now - self.duration:
            self.history.pop()
        if len(self.history) >= limit:
            return self.throttle_failure()
        self.history.insert(0, self.now)
        cache_backend.set(self.key, self.history, self.duration)
        return True

    def allow_request(self, request, view):
        self.scope = getattr(view, self.scope_attr, None)
        if not self.scope:
            return True

        self.rate = self.get_rate()
        self.num_requests, self.duration = self.parse_rate(self.rate)
        if self.rate is None:
            return True

        self.key = self.get_cache_key(request, view)
        if self.key is None:
            return True

        try:
            primary_cache = self._get_primary_cache()
            return self._evaluate_history(primary_cache, self.num_requests)
        except (DatabaseError, RuntimeError) as exc:
            fail_closed_scopes = frozenset(
                getattr(settings, 'THROTTLE_FAIL_CLOSED_SCOPES', DEFAULT_FAIL_CLOSED_SCOPES)
            )
            fail_closed = self.scope in fail_closed_scopes
            logger.warning(
                'Shared rate-limit cache unavailable.',
                extra={
                    'event': 'throttle_cache_degraded',
                    'scope': self.scope,
                    'fail_closed': fail_closed,
                    'error_type': type(exc).__name__,
                },
            )
            if fail_closed:
                raise ThrottleCacheUnavailableError() from exc

            fallback_limit = max(1, self.num_requests // 2)
            fallback_cache = self._get_fallback_cache()
            return self._evaluate_history(fallback_cache, fallback_limit)
