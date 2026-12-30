import time
from django.conf import settings
from django.core.cache import caches
from django.db import DatabaseError, connection
from django.utils import timezone
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.payments.ops import build_payment_ops_telemetry
from common.permissions import IsSuperOrTechAdmin


class HealthCheckView(APIView):
    """Lightweight DB connectivity health check without leaking environment details."""

    permission_classes = [AllowAny]

    def get(self, request):
        try:
            with connection.cursor() as cursor:
                cursor.execute('SELECT 1;')
                cursor.fetchone()
            return Response({'status': 'ok', 'database': 'connected'})
        except Exception:
            return Response({'status': 'degraded', 'database': 'unavailable'}, status=503)


class AdminOpsHealthView(APIView):
    """
    Aggregate-only operational health and backlog telemetry restricted to SUPER_ADMIN
    and TECH_ADMIN. Never exposes secrets, raw payloads, or participant PII.
    """

    permission_classes = [IsSuperOrTechAdmin]

    def get(self, request):
        now = timezone.now()
        overall_status = 'ok'

        # 1. Database connectivity & active connection count
        db_info: dict[str, object] = {'status': 'unavailable'}
        db_t0 = time.perf_counter()
        try:
            with connection.cursor() as cursor:
                cursor.execute('SELECT 1;')
                cursor.fetchone()
                active_connections = None
                if connection.vendor == 'postgresql':
                    cursor.execute(
                        'SELECT count(*) FROM pg_stat_activity WHERE datname = current_database();'
                    )
                    row = cursor.fetchone()
                    active_connections = int(row[0]) if row else None
            db_info = {
                'status': 'ok',
                'latency_ms': round((time.perf_counter() - db_t0) * 1000.0, 2),
                'active_connections': active_connections,
            }
        except Exception:
            overall_status = 'degraded'
            return Response(
                {
                    'status': overall_status,
                    'timestamp': now.isoformat(),
                    'database': db_info,
                },
                status=503,
            )

        # 2. Shared DatabaseCache probe
        cache_info: dict[str, object] = {'status': 'degraded'}
        cache_t0 = time.perf_counter()
        probe_key = '__ops_health_probe__'
        try:
            default_cache = caches['default']
            default_cache.set(probe_key, 'ok', timeout=15)
            probe_val = default_cache.get(probe_key)
            default_cache.delete(probe_key)
            entry_count = None
            cache_table = getattr(default_cache, '_table', None)
            if cache_table:
                with connection.cursor() as cursor:
                    cursor.execute(f'SELECT COUNT(*) FROM {connection.ops.quote_name(cache_table)};')
                    row = cursor.fetchone()
                    entry_count = int(row[0]) if row else 0
            cache_ok = probe_val == 'ok'
            if not cache_ok:
                overall_status = 'degraded'
            cache_info = {
                'status': 'ok' if cache_ok else 'degraded',
                'latency_ms': round((time.perf_counter() - cache_t0) * 1000.0, 2),
                'entry_count': entry_count,
            }
        except (DatabaseError, Exception):
            overall_status = 'degraded'

        payment_ops = build_payment_ops_telemetry(now=now)
        is_super_admin = bool(
            request.user.is_superuser or getattr(request.user, 'role', '') == 'SUPER_ADMIN'
        )
        payload = {
            'status': overall_status,
            'timestamp': now.isoformat(),
            'database': db_info,
            'cache': cache_info,
            **payment_ops,
            'config': {
                'proxy_hops_configured': settings.REST_FRAMEWORK.get('NUM_PROXIES') is not None,
                'internal_cron_configured': bool(getattr(settings, 'INTERNAL_CRON_SECRET', '')),
                'async_dispatch_only': bool(getattr(settings, 'EMAIL_ASYNC_DISPATCH_ONLY', False)),
                'ops_alert_emails_configured': bool(getattr(settings, 'OPS_ALERT_EMAILS', [])),
            },
        }
        if is_super_admin:
            xff_raw = (request.META.get('HTTP_X_FORWARDED_FOR') or '').strip()
            xff_hop_count = len([part for part in xff_raw.split(',') if part.strip()]) if xff_raw else 0
            configured_num_proxies = settings.REST_FRAMEWORK.get('NUM_PROXIES')
            payload['proxy_diagnostics'] = {
                'configured_num_proxies': configured_num_proxies,
                'configuration_status': (
                    'configured' if configured_num_proxies is not None else 'unset_uses_drf_default'
                ),
                'observed_headers': {
                    'x_forwarded_for_present': bool(xff_raw),
                    'x_forwarded_for_hop_count': xff_hop_count,
                    'cf_connecting_ip_present': bool((request.META.get('HTTP_CF_CONNECTING_IP') or '').strip()),
                    'true_client_ip_present': bool((request.META.get('HTTP_TRUE_CLIENT_IP') or '').strip()),
                    'x_forwarded_proto': (request.META.get('HTTP_X_FORWARDED_PROTO') or '').strip()[:16],
                },
                'note': (
                    'Observed header structure reflects the current caller path only. '
                    'Verify trusted CDN and load balancer hops explicitly before changing DRF_NUM_PROXIES.'
                ),
            }

        return Response(payload, status=200)
