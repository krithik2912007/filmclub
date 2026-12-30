import json
import logging
from io import StringIO
from datetime import timedelta
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import caches
from django.core.cache.backends.db import DatabaseCache
from django.core.management import call_command
from django.db import DatabaseError, connection
from django.db.migrations.executor import MigrationExecutor
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import OTPChallenge
from apps.events.models import Event
from apps.notifications.models import EmailOutbox
from apps.notifications.services import (
    OUTBOX_FLUSH_ADVISORY_LOCK_KEY,
    enqueue_email,
    flush_email_outbox,
)
from common.observability import JsonLogFormatter, SensitiveDataFilter

User = get_user_model()


def _make_published_event(slug: str, order: int = 1, scheduled: bool = True) -> Event:
    return Event.objects.create(
        slug=slug,
        official_name=f'Event {slug}',
        short_name=slug.upper()[:12],
        code=f'E{order}',
        category='Screening',
        edition='2027',
        format_label='Short Film',
        registration_mode=Event.RegistrationMode.TEAM,
        fee_paise=50000,
        capacity=20,
        capacity_unit=Event.CapacityUnit.BOOKINGS,
        day=Event.FestivalDay.DAY_1 if scheduled else Event.FestivalDay.UNSCHEDULED,
        is_published=True,
        is_registration_open=True,
        is_schedule_published=scheduled,
        display_order=order,
    )


@pytest.mark.django_db
def test_schedule_orm_bounded_queries_and_cache_control_headers():
    for idx in range(1, 7):
        _make_published_event(f'p3-sched-{idx}', order=idx, scheduled=(idx % 2 == 0))

    anon = APIClient()
    with CaptureQueriesContext(connection) as ctx:
        sched_res = anon.get('/api/schedule/')

    assert sched_res.status_code == 200
    assert len(ctx) <= 5
    assert sched_res['Cache-Control'] == 'private, max-age=15, stale-while-revalidate=30'
    assert 'public' not in sched_res['Cache-Control'].lower()

    list_res = anon.get('/api/events/')
    assert list_res.status_code == 200
    assert list_res['Cache-Control'] == 'private, max-age=15, stale-while-revalidate=30'

    detail_res = anon.get('/api/events/p3-sched-1/')
    assert detail_res.status_code == 200
    assert detail_res['Cache-Control'] == 'private, max-age=15, stale-while-revalidate=30'

    me_res = anon.get('/api/auth/me/')
    assert me_res.status_code == 200
    assert me_res['Cache-Control'] == 'no-store'


@pytest.mark.django_db
def test_database_cache_table_migration_is_repeatable_and_non_destructive():
    cache_backend = caches['default']
    assert isinstance(cache_backend, DatabaseCache)

    cache_backend.set('p3-persist-key', {'ok': True}, timeout=60)
    # Re-running createcachetable on an existing table must be a safe no-op
    call_command('createcachetable', verbosity=0)
    assert cache_backend.get('p3-persist-key') == {'ok': True}

    executor = MigrationExecutor(connection)
    targets_back = [('events', '0003_event_capacity_unit_alter_event_capacity')]
    targets_fwd = [('events', '0004_create_cache_table')]
    executor.migrate(targets_back)
    executor.loader.build_graph()
    executor.migrate(targets_fwd)

    assert cache_backend.get('p3-persist-key') == {'ok': True}
    cache_backend.delete('p3-persist-key')


@pytest.mark.django_db
def test_proxy_identification_blocks_spoofed_xff_and_shares_cache_across_workers():
    caches['default'].clear()
    try:
        # Two independent DatabaseCache instances mirror two separate Gunicorn workers
        worker_a = DatabaseCache('django_cache', {'OPTIONS': {'MAX_ENTRIES': 10000, 'CULL_FREQUENCY': 4}})
        worker_b = DatabaseCache('django_cache', {'OPTIONS': {'MAX_ENTRIES': 10000, 'CULL_FREQUENCY': 4}})
        worker_a.set('p3-shared-worker-key', ['marker'], timeout=30)
        assert worker_b.get('p3-shared-worker-key') == ['marker']

        with override_settings(
            REST_FRAMEWORK={
                'DEFAULT_AUTHENTICATION_CLASSES': ['rest_framework.authentication.SessionAuthentication'],
                'DEFAULT_PERMISSION_CLASSES': ['rest_framework.permissions.AllowAny'],
                'DEFAULT_PAGINATION_CLASS': 'common.pagination.StandardPagination',
                'PAGE_SIZE': 50,
                'NUM_PROXIES': 2,
                'DEFAULT_THROTTLE_RATES': {
                    'login': '2/min',
                    'otp_send': '5/min',
                    'otp_verify': '10/min',
                    'password_reset': '5/min',
                    'password_reset_confirm': '10/min',
                    'admin_write': '60/min',
                    'booking_create': '20/min',
                    'payment_action': '30/min',
                    'checkin_scan': '120/min',
                },
            }
        ):
            cli = APIClient()
            # Genuine client IP is 2nd from right (198.51.100.77); spoofed leftmost IPs rotate every attempt
            for idx in range(2):
                res = cli.post(
                    '/api/auth/login/',
                    {'email': 'nobody@rec.edu', 'password': 'WrongPassword123!'},
                    format='json',
                    HTTP_X_FORWARDED_FOR=f'1.1.1.{idx + 10}, 198.51.100.77, 10.0.0.10',
                )
                assert res.status_code == 401

            # 3rd request from same genuine client IP with a different spoofed left-side IP MUST be 429
            blocked = cli.post(
                '/api/auth/login/',
                {'email': 'nobody@rec.edu', 'password': 'WrongPassword123!'},
                format='json',
                HTTP_X_FORWARDED_FOR='9.9.9.9, 8.8.8.8, 198.51.100.77, 10.0.0.10',
            )
            assert blocked.status_code == 429

            # A different genuine client IP still succeeds
            other_client = cli.post(
                '/api/auth/login/',
                {'email': 'nobody@rec.edu', 'password': 'WrongPassword123!'},
                format='json',
                HTTP_X_FORWARDED_FOR='1.1.1.99, 203.0.113.88, 10.0.0.10',
            )
            assert other_client.status_code == 401
    finally:
        caches['default'].clear()


@pytest.mark.django_db
def test_cache_failure_fails_closed_for_auth_and_signup_email_spend_but_uses_locmem_for_authenticated_locks():
    caches['default'].clear()
    caches['throttle_fallback'].clear()

    event = _make_published_event('p3-fallback-ev', order=1, scheduled=True)
    participant = User.objects.create_user(
        email='p3.part@rec.edu',
        password='StrongPassword2027!',
        full_name='Phase 3 Participant',
        role=User.Role.PARTICIPANT,
        is_verified=True,
    )
    volunteer = User.objects.create_user(
        email='p3.vol@rec.edu',
        password='StrongPassword2027!',
        full_name='Phase 3 Volunteer',
        role=User.Role.VOLUNTEER,
        is_verified=True,
    )

    with patch('common.throttling.ResilientScopedRateThrottle._get_primary_cache') as mock_primary:
        mock_primary.return_value.get.side_effect = DatabaseError('django_cache table unavailable')

        anon = APIClient()
        # Group A: Signup, Login OTP/Resend, OTP Verify, Password Reset, Confirm & Login must ALL fail closed (503)
        signup_res = anon.post(
            '/api/auth/signup/',
            {
                'email': 'spammer@rec.edu',
                'full_name': 'Spam Test',
                'phone': '9876543210',
                'password': 'StrongPassword2027!',
            },
            format='json',
        )
        assert signup_res.status_code == 503

        otp_send_res = anon.post(
            '/api/auth/otp/send/',
            {'email': participant.email, 'purpose': OTPChallenge.Purpose.LOGIN_OTP},
            format='json',
        )
        assert otp_send_res.status_code == 503

        otp_verify_res = anon.post(
            '/api/auth/otp/verify/',
            {'email': participant.email, 'code': '123456', 'purpose': OTPChallenge.Purpose.LOGIN_OTP},
            format='json',
        )
        assert otp_verify_res.status_code == 503

        pw_req_res = anon.post(
            '/api/auth/password-reset/request/',
            {'email': participant.email},
            format='json',
        )
        assert pw_req_res.status_code == 503

        pw_otp_res = anon.post(
            '/api/auth/password-reset/',
            {'email': participant.email, 'code': '123456', 'new_password': 'AnotherStrongPassword2027!'},
            format='json',
        )
        assert pw_otp_res.status_code == 503

        pw_confirm_res = anon.post(
            '/api/auth/password-reset/confirm/',
            {'token': 'invalid-token-placeholder', 'new_password': 'AnotherStrongPassword2027!'},
            format='json',
        )
        assert pw_confirm_res.status_code == 503

        login_res = anon.post(
            '/api/auth/login/',
            {'email': participant.email, 'password': 'StrongPassword2027!'},
            format='json',
        )
        assert login_res.status_code == 503

        # Group B: Authenticated lock-protected endpoints use conservative per-worker LocMemCache fallback
        with override_settings(
            REST_FRAMEWORK={
                'DEFAULT_AUTHENTICATION_CLASSES': ['rest_framework.authentication.SessionAuthentication'],
                'DEFAULT_PERMISSION_CLASSES': ['rest_framework.permissions.AllowAny'],
                'DEFAULT_PAGINATION_CLASS': 'common.pagination.StandardPagination',
                'PAGE_SIZE': 50,
                'NUM_PROXIES': None,
                'DEFAULT_THROTTLE_RATES': {
                    'login': '10/min',
                    'otp_send': '5/min',
                    'otp_verify': '10/min',
                    'password_reset': '5/min',
                    'password_reset_confirm': '10/min',
                    'admin_write': '60/min',
                    'booking_create': '4/min',
                    'payment_action': '30/min',
                    'checkin_scan': '4/min',
                },
            }
        ):
            vol_cli = APIClient()
            vol_cli.force_authenticate(user=volunteer)
            # Half of 4/min = 2 per worker -> 1st & 2nd proceed (404 ticket not found), 3rd throttles (429)
            r1 = vol_cli.post('/api/checkin/lookup/', {'ticket_code': 'FF27-TKT-NONE1'}, format='json')
            r2 = vol_cli.post('/api/checkin/lookup/', {'ticket_code': 'FF27-TKT-NONE2'}, format='json')
            r3 = vol_cli.post('/api/checkin/lookup/', {'ticket_code': 'FF27-TKT-NONE3'}, format='json')
            assert r1.status_code == 404
            assert r2.status_code == 404
            assert r3.status_code == 429

            part_cli = APIClient()
            part_cli.force_authenticate(user=participant)
            b1 = part_cli.post('/api/bookings/', {'event_slug': event.slug, 'members': []}, format='json')
            b2 = part_cli.post('/api/bookings/', {'event_slug': event.slug, 'members': []}, format='json')
            b3 = part_cli.post('/api/bookings/', {'event_slug': event.slug, 'members': []}, format='json')
            assert b1.status_code == 400
            assert b2.status_code == 400
            assert b3.status_code == 429


@pytest.mark.django_db(transaction=True)
def test_outbox_advisory_lock_overlap_cleanup_and_deadline_cutoff():
    import psycopg
    from django.conf import settings

    EmailOutbox.objects.all().delete()
    item_1 = enqueue_email(
        recipient_email='first@rec.edu',
        subject='First Due',
        body_text='Body 1',
        template_key='TEST_1',
        dispatch_after_commit=False,
    )
    item_2 = enqueue_email(
        recipient_email='second@rec.edu',
        subject='Second Due',
        body_text='Body 2',
        template_key='TEST_2',
        dispatch_after_commit=False,
    )

    db_cfg = settings.DATABASES['default']
    if db_cfg.get('HOST'):
        ext_conn = psycopg.connect(
            dbname=db_cfg['NAME'],
            user=db_cfg['USER'],
            password=db_cfg['PASSWORD'],
            host=db_cfg['HOST'],
            port=db_cfg['PORT'],
            autocommit=True,
        )
    else:
        ext_conn = psycopg.connect(settings.DATABASE_URL, autocommit=True)

    # 1. Overlapping flush skips cleanly when external connection holds session advisory lock
    try:
        try:
            with ext_conn.cursor() as cur:
                cur.execute('SELECT pg_try_advisory_lock(%s);', [OUTBOX_FLUSH_ADVISORY_LOCK_KEY])
                assert cur.fetchone()[0] is True

            overlap_stats = flush_email_outbox(max_items=10, deadline_seconds=10.0)
            assert overlap_stats['skipped_overlap'] is True
            assert overlap_stats['checked'] == 0
            item_1.refresh_from_db()
            assert item_1.status == EmailOutbox.Status.PENDING
        finally:
            with ext_conn.cursor() as cur:
                cur.execute('SELECT pg_advisory_unlock(%s);', [OUTBOX_FLUSH_ADVISORY_LOCK_KEY])

        # 2. Provider exception releases advisory lock cleanly via finally block
        with patch('apps.notifications.services._send_via_provider', side_effect=RuntimeError('Brevo timeout')):
            fail_stats = flush_email_outbox(max_items=1, deadline_seconds=10.0)
            assert fail_stats['failed'] == 1
            assert fail_stats['skipped_overlap'] is False

        # External connection MUST immediately acquire lock (proves lock was released after exception)
        with ext_conn.cursor() as cur:
            cur.execute('SELECT pg_try_advisory_lock(%s);', [OUTBOX_FLUSH_ADVISORY_LOCK_KEY])
            assert cur.fetchone()[0] is True
            cur.execute('SELECT pg_advisory_unlock(%s);', [OUTBOX_FLUSH_ADVISORY_LOCK_KEY])

        # 3. Deadline stops processing before claiming remaining queued jobs AND releases lock
        item_1.next_retry_at = timezone.now() - timedelta(seconds=5)
        item_1.save(update_fields=['next_retry_at'])

        with patch('apps.notifications.services._monotonic_now', side_effect=[100.0, 100.1, 125.0]):
            dl_stats = flush_email_outbox(max_items=10, deadline_seconds=18.0)

        assert dl_stats['checked'] == 1
        assert dl_stats['sent'] == 1
        assert dl_stats['stopped_early'] is True
        item_2.refresh_from_db()
        assert item_2.status == EmailOutbox.Status.PENDING  # Left safely queued

        with ext_conn.cursor() as cur:
            cur.execute('SELECT pg_try_advisory_lock(%s);', [OUTBOX_FLUSH_ADVISORY_LOCK_KEY])
            assert cur.fetchone()[0] is True
            cur.execute('SELECT pg_advisory_unlock(%s);', [OUTBOX_FLUSH_ADVISORY_LOCK_KEY])
    finally:
        ext_conn.close()


@pytest.mark.django_db
def test_internal_outbox_flush_auth_and_safe_response():
    enqueue_email(
        recipient_email='cron.target@rec.edu',
        subject='Cron Test',
        body_text='Queued body',
        template_key='CRON_TEST',
        dispatch_after_commit=False,
    )
    anon = APIClient()

    with override_settings(INTERNAL_CRON_SECRET=''):
        unconfigured = anon.post('/api/internal/outbox/flush/')
        assert unconfigured.status_code == 503

    with override_settings(INTERNAL_CRON_SECRET='test-cron-secret-value-123456'):
        assert anon.get('/api/internal/outbox/flush/').status_code == 405
        assert anon.post('/api/internal/outbox/flush/').status_code == 403
        assert anon.post('/api/internal/outbox/flush/', HTTP_X_CRON_SECRET='wrong').status_code == 403

        ok = anon.post(
            '/api/internal/outbox/flush/',
            HTTP_X_CRON_SECRET='test-cron-secret-value-123456',
        )
        assert ok.status_code == 200
        body = ok.json()
        assert body['sent'] >= 1
        serialized = json.dumps(body)
        assert 'cron.target@rec.edu' not in serialized
        assert 'Queued body' not in serialized
        assert ok['Cache-Control'] == 'no-store'


@pytest.mark.django_db
def test_structured_logging_redacts_secrets_and_validates_request_id():
    stream = StringIO()
    handler = logging.StreamHandler(stream)
    handler.addFilter(SensitiveDataFilter())
    handler.setFormatter(JsonLogFormatter())

    http_log = logging.getLogger('filmfest.http')
    throttle_log = logging.getLogger('filmfest.throttling')
    old_handlers_http = list(http_log.handlers)
    old_handlers_thr = list(throttle_log.handlers)
    http_log.handlers = [handler]
    throttle_log.handlers = [handler]
    http_log.setLevel(logging.INFO)
    throttle_log.setLevel(logging.INFO)

    try:
        user = User.objects.create_user(
            email='log.secret@rec.edu',
            password='SecretPassword2027!',
            full_name='Log Test User',
            role=User.Role.PARTICIPANT,
            is_verified=True,
        )
        cli = APIClient()
        # Malformed request ID with newline must be replaced by clean generated UUID
        res_bad_id = cli.post(
            '/api/auth/login/',
            {'email': 'log.secret@rec.edu', 'password': 'SecretPassword2027!'},
            format='json',
            HTTP_X_REQUEST_ID='bad id!!\ninjected',
            HTTP_AUTHORIZATION='Bearer super-secret-bearer',
            HTTP_COOKIE='sessionid=secret-cookie-value',
        )
        assert res_bad_id.status_code == 200
        generated_id = res_bad_id['X-Request-ID']
        assert len(generated_id) == 32
        assert '\n' not in generated_id

        # Valid request ID is preserved
        res_good_id = cli.get('/api/events/', HTTP_X_REQUEST_ID='req-trace-abc12345')
        assert res_good_id.status_code == 200
        assert res_good_id['X-Request-ID'] == 'req-trace-abc12345'

        # Simulate sanitized message logging an accidental email / QR payload
        throttle_log.warning('Attempted lookup for log.secret@rec.edu token FF27.abc123.sig456')

        output = stream.getvalue()
        lines = [json.loads(line) for line in output.strip().splitlines() if line.strip()]
        assert len(lines) >= 3
        for rec in lines:
            assert 'timestamp' in rec
            assert 'request_id' in rec
        http_records = [r for r in lines if r.get('event') == 'http_request']
        assert any(
            r.get('db_queries', 0) > 0 and 'db_ms' in r and isinstance(r.get('status_code'), int)
            for r in http_records
        )

        assert 'SecretPassword2027!' not in output
        assert 'super-secret-bearer' not in output
        assert 'secret-cookie-value' not in output
        assert 'log.secret@rec.edu' not in output
        assert 'FF27.abc123.sig456' not in output
        assert 'SELECT ' not in output
        assert '[REDACTED_EMAIL]' in output
        assert '[REDACTED_QR]' in output
    finally:
        http_log.handlers = old_handlers_http
        throttle_log.handlers = old_handlers_thr


@pytest.mark.django_db
def test_admin_ops_health_permissions_and_cache_degraded_reporting():
    participant = User.objects.create_user(
        email='ops.part@rec.edu', password='StrongPassword2027!', role=User.Role.PARTICIPANT, is_verified=True
    )
    volunteer = User.objects.create_user(
        email='ops.vol@rec.edu', password='StrongPassword2027!', role=User.Role.VOLUNTEER, is_verified=True
    )
    coord = User.objects.create_user(
        email='ops.coord@rec.edu', password='StrongPassword2027!', role=User.Role.EVENT_COORDINATOR, is_verified=True
    )
    finance = User.objects.create_user(
        email='ops.fin@rec.edu', password='StrongPassword2027!', role=User.Role.FINANCE_ADMIN, is_verified=True
    )
    tech = User.objects.create_user(
        email='ops.tech@rec.edu', password='StrongPassword2027!', role=User.Role.TECH_ADMIN, is_verified=True
    )
    super_admin = User.objects.create_user(
        email='ops.super@rec.edu', password='StrongPassword2027!', role=User.Role.SUPER_ADMIN, is_verified=True
    )

    # Create one expired-lease PROCESSING row to verify backlog visibility
    stale_outbox = enqueue_email(
        recipient_email='ops.leak@rec.edu',
        subject='Secret Subject Should Never Appear',
        body_text='Secret Body',
        template_key='OPS_CHECK',
        dispatch_after_commit=False,
    )
    stale_outbox.status = EmailOutbox.Status.PROCESSING
    stale_outbox.locked_until = timezone.now() - timedelta(minutes=2)
    stale_outbox.save(update_fields=['status', 'locked_until'])

    assert APIClient().get('/api/admin/ops/health/').status_code == 403
    for denied_user in (participant, volunteer, coord, finance):
        c = APIClient()
        c.force_authenticate(user=denied_user)
        assert c.get('/api/admin/ops/health/').status_code == 403

    for allowed_user in (tech, super_admin):
        c = APIClient()
        c.force_authenticate(user=allowed_user)
        res = c.get('/api/admin/ops/health/')
        assert res.status_code == 200
        assert res['Cache-Control'] == 'no-store'
        data = res.json()
        assert data['status'] == 'ok'
        assert data['database']['status'] == 'ok'
        assert data['cache']['status'] == 'ok'
        assert data['outbox']['expired_leases'] >= 1
        dumped = json.dumps(data)
        assert 'ops.leak@rec.edu' not in dumped
        assert 'Secret Subject' not in dumped

    # Cache failure flips status -> degraded while still reporting DB/outbox telemetry
    tech_cli = APIClient()
    tech_cli.force_authenticate(user=tech)
    with patch('django.core.cache.backends.db.DatabaseCache.set', side_effect=DatabaseError('cache unavailable')):
        deg_res = tech_cli.get('/api/admin/ops/health/')
    assert deg_res.status_code == 200
    assert deg_res.json()['status'] == 'degraded'
    assert deg_res.json()['cache']['status'] == 'degraded'
