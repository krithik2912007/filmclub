import base64
import email.utils
import hashlib
import hmac
import http.client
import json
import logging
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any
from django.conf import settings

logger = logging.getLogger('filmfest.payments.gateway')


class GatewayConfigurationError(Exception):
    """Raised when Razorpay credentials are missing or still set to placeholders."""


class GatewayRequestError(Exception):
    """Raised when Razorpay API rejects or fails an HTTP request."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        is_ambiguous: bool = True,
        classification: str = 'GATEWAY_ERROR',
        retry_after_seconds: float | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.is_ambiguous = is_ambiguous
        self.classification = classification
        self.retry_after_seconds = retry_after_seconds


def _is_placeholder(value: str) -> bool:
    lowered = (value or '').strip().lower()
    return (
        not lowered
        or 'placeholder' in lowered
        or 'replace_with' in lowered
    )


def get_razorpay_credentials() -> tuple[str, str]:
    key_id = getattr(settings, 'RAZORPAY_KEY_ID', '').strip()
    key_secret = getattr(settings, 'RAZORPAY_KEY_SECRET', '').strip()
    if _is_placeholder(key_id) or _is_placeholder(key_secret):
        raise GatewayConfigurationError(
            'Razorpay API credentials (RAZORPAY_KEY_ID / RAZORPAY_KEY_SECRET) are not configured.'
        )
    if getattr(settings, 'RAZORPAY_TEST_MODE_ONLY', False) and not key_id.startswith('rzp_test_'):
        raise GatewayConfigurationError(
            'Preview environment permits Razorpay Test Mode credentials (rzp_test_*) only.'
        )
    return key_id, key_secret


def get_razorpay_webhook_secret() -> str:
    secret = getattr(settings, 'RAZORPAY_WEBHOOK_SECRET', '').strip()
    if _is_placeholder(secret):
        raise GatewayConfigurationError(
            'Razorpay webhook secret (RAZORPAY_WEBHOOK_SECRET) is not configured.'
        )
    return secret


def _parse_retry_after(header_value: str | None) -> float | None:
    raw = (header_value or '').strip()
    if not raw:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        pass
    try:
        parsed_dt = email.utils.parsedate_to_datetime(raw)
        if parsed_dt.tzinfo is None:
            parsed_dt = parsed_dt.replace(tzinfo=timezone.utc)
        return max(0.0, (parsed_dt - datetime.now(timezone.utc)).total_seconds())
    except Exception:
        return None


def _log_gateway_error(
    *,
    method: str,
    path: str,
    classification: str,
    is_ambiguous: bool,
    exc: Exception,
    status_code: int | None = None,
    retry_after_seconds: float | None = None,
) -> None:
    safe_path = path.split('?', 1)[0]
    logger.warning(
        'Razorpay gateway request classified as error.',
        extra={
            'event': 'razorpay_gateway_error',
            'method': method,
            'path': safe_path,
            'status_code': status_code,
            'error_type': type(exc).__name__,
            'classification': classification,
            'is_ambiguous': is_ambiguous,
            'retry_after_seconds': retry_after_seconds,
        },
    )


def _razorpay_request(
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
    *,
    timeout_seconds: float = 15.0,
    allow_429_retry: bool = False,
    max_429_retries: int = 2,
    max_retry_budget_seconds: float = 3.0,
) -> dict[str, Any]:
    key_id, key_secret = get_razorpay_credentials()
    auth_token = base64.b64encode(f'{key_id}:{key_secret}'.encode('utf-8')).decode('ascii')

    method_upper = method.upper()
    headers = {
        'Authorization': f'Basic {auth_token}',
        'Accept': 'application/json',
    }
    data = None
    if payload is not None:
        headers['Content-Type'] = 'application/json'
        data = json.dumps(payload).encode('utf-8')

    deadline = time.monotonic() + max(0.1, float(timeout_seconds))
    retry_deadline = time.monotonic() + max(0.0, float(max_retry_budget_seconds))
    attempts = 0
    max_attempts = 1 + (max(0, max_429_retries) if allow_429_retry else 0)

    while True:
        attempts += 1
        remaining_timeout = deadline - time.monotonic()
        if remaining_timeout <= 0.05:
            err = GatewayRequestError(
                'Razorpay request deadline exceeded before attempt.',
                is_ambiguous=True,
                classification='DEADLINE_EXCEEDED',
            )
            _log_gateway_error(
                method=method_upper,
                path=path,
                classification=err.classification,
                is_ambiguous=True,
                exc=err,
            )
            raise err

        req = urllib.request.Request(
            url=f'https://api.razorpay.com/v1{path}',
            data=data,
            headers=headers,
            method=method_upper,
        )

        try:
            with urllib.request.urlopen(req, timeout=remaining_timeout) as resp:
                raw_bytes = resp.read()
            decoded_text = raw_bytes.decode('utf-8')
            parsed = json.loads(decoded_text)
            if not isinstance(parsed, dict):
                raise ValueError('Razorpay JSON payload is not an object.')
            return parsed
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read().decode('utf-8', 'replace')
            except Exception:
                body = ''
            code = int(exc.code)
            retry_after = _parse_retry_after(exc.headers.get('Retry-After') if exc.headers else None)

            if code == 429:
                now_mono = time.monotonic()
                remaining_budget = min(retry_deadline, deadline) - now_mono
                backoff_delay = retry_after if retry_after is not None else min(0.25 * (2 ** (attempts - 1)), 1.0)
                if (
                    allow_429_retry
                    and attempts < max_attempts
                    and remaining_budget > 0.05
                    and backoff_delay <= remaining_budget
                ):
                    logger.warning(
                        'Razorpay HTTP 429 rate limited idempotent GET; backing off within deadline.',
                        extra={
                            'event': 'razorpay_gateway_retry',
                            'method': method_upper,
                            'path': path.split('?', 1)[0],
                            'status_code': 429,
                            'classification': 'HTTP_429_RATE_LIMITED',
                            'retry_after_seconds': retry_after,
                        },
                    )
                    if backoff_delay > 0:
                        time.sleep(backoff_delay)
                    continue

                err = GatewayRequestError(
                    f'Razorpay HTTP 429: {body[:240]}',
                    status_code=429,
                    is_ambiguous=True,
                    classification='HTTP_429_RATE_LIMITED',
                    retry_after_seconds=retry_after,
                )
                _log_gateway_error(
                    method=method_upper,
                    path=path,
                    classification=err.classification,
                    is_ambiguous=True,
                    exc=exc,
                    status_code=429,
                    retry_after_seconds=retry_after,
                )
                raise err from exc

            if code == 408:
                classification = 'HTTP_408_TIMEOUT'
                is_ambiguous = True
            elif 400 <= code < 500:
                classification = f'HTTP_{code}_REJECTED'
                is_ambiguous = False
            else:
                classification = f'HTTP_{code}_SERVER_ERROR'
                is_ambiguous = True

            err = GatewayRequestError(
                f'Razorpay HTTP {code}: {body[:240]}',
                status_code=code,
                is_ambiguous=is_ambiguous,
                classification=classification,
                retry_after_seconds=retry_after,
            )
            _log_gateway_error(
                method=method_upper,
                path=path,
                classification=classification,
                is_ambiguous=is_ambiguous,
                exc=exc,
                status_code=code,
                retry_after_seconds=retry_after,
            )
            raise err from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, (TimeoutError, socket.timeout)):
                classification = 'TIMEOUT'
            else:
                classification = 'NETWORK_URL_ERROR'
            err = GatewayRequestError(
                f'Unable to reach Razorpay API: {exc.reason}',
                is_ambiguous=True,
                classification=classification,
            )
            _log_gateway_error(
                method=method_upper,
                path=path,
                classification=classification,
                is_ambiguous=True,
                exc=exc,
            )
            raise err from exc
        except (TimeoutError, socket.timeout) as exc:
            err = GatewayRequestError(
                f'Razorpay request timed out: {type(exc).__name__}',
                is_ambiguous=True,
                classification='TIMEOUT',
            )
            _log_gateway_error(
                method=method_upper,
                path=path,
                classification=err.classification,
                is_ambiguous=True,
                exc=exc,
            )
            raise err from exc
        except http.client.HTTPException as exc:
            err = GatewayRequestError(
                f'Razorpay HTTP protocol failure: {type(exc).__name__}',
                is_ambiguous=True,
                classification='HTTP_PROTOCOL_ERROR',
            )
            _log_gateway_error(
                method=method_upper,
                path=path,
                classification=err.classification,
                is_ambiguous=True,
                exc=exc,
            )
            raise err from exc
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError, TypeError) as exc:
            err = GatewayRequestError(
                f'Malformed or truncated Razorpay response: {type(exc).__name__}',
                is_ambiguous=True,
                classification='MALFORMED_RESPONSE',
            )
            _log_gateway_error(
                method=method_upper,
                path=path,
                classification=err.classification,
                is_ambiguous=True,
                exc=exc,
            )
            raise err from exc
        except OSError as exc:
            err = GatewayRequestError(
                f'Razorpay transport failure: {type(exc).__name__}',
                is_ambiguous=True,
                classification='SOCKET_TRANSPORT_ERROR',
            )
            _log_gateway_error(
                method=method_upper,
                path=path,
                classification=err.classification,
                is_ambiguous=True,
                exc=exc,
            )
            raise err from exc


def create_razorpay_order(
    *,
    amount_paise: int,
    currency: str,
    receipt: str,
    notes: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Create an authoritative Razorpay order for the booking amount without blind retries."""
    return _razorpay_request(
        'POST',
        '/orders',
        {
            'amount': int(amount_paise),
            'currency': currency,
            'receipt': receipt,
            'notes': notes or {},
        },
        allow_429_retry=False,
    )


def fetch_order(razorpay_order_id: str) -> dict[str, Any]:
    """Fetch a single Razorpay order's authoritative state."""
    return _razorpay_request(
        'GET',
        f'/orders/{urllib.parse.quote(razorpay_order_id)}',
        allow_429_retry=True,
    )


def fetch_orders_by_receipt(receipt: str) -> list[dict[str, Any]]:
    """Query Razorpay Orders API by internal receipt key to recover ambiguous order creations."""
    clean = (receipt or '').strip()
    if not clean:
        return []
    data = _razorpay_request(
        'GET',
        f'/orders?receipt={urllib.parse.quote(clean)}',
        allow_429_retry=True,
    )
    items = data.get('items', [])
    return items if isinstance(items, list) else []


def fetch_order_payments(razorpay_order_id: str) -> list[dict[str, Any]]:
    """Fetch payment attempts linked to an existing Razorpay order for reconciliation."""
    data = _razorpay_request(
        'GET',
        f'/orders/{urllib.parse.quote(razorpay_order_id)}/payments',
        allow_429_retry=True,
    )
    items = data.get('items', [])
    return items if isinstance(items, list) else []


def verify_checkout_signature(
    *,
    razorpay_order_id: str,
    razorpay_payment_id: str,
    razorpay_signature: str,
) -> bool:
    """Verify Razorpay Checkout callback HMAC-SHA256 signature."""
    _, key_secret = get_razorpay_credentials()
    message = f'{razorpay_order_id}|{razorpay_payment_id}'.encode('utf-8')
    expected = hmac.new(key_secret.encode('utf-8'), message, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, (razorpay_signature or '').strip())


def verify_webhook_signature(*, raw_body: bytes, signature: str) -> bool:
    """Verify Razorpay webhook X-Razorpay-Signature against raw request body."""
    secret = get_razorpay_webhook_secret()
    expected = hmac.new(secret.encode('utf-8'), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, (signature or '').strip())