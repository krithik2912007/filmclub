import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.db import DatabaseError, connections
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.bookings.models import Booking, BookingMember
from apps.events.models import Event
from apps.notifications.models import EmailOutbox
from apps.notifications.services import enqueue_email, flush_email_outbox
from apps.payments.alerts import SEVERITY_RANK, run_ops_alert_check
from apps.payments.models import (
    FinancialEvent,
    OpsAlertState,
    Payment,
    PaymentOrderAttempt,
    ReconciliationRun,
    WebhookEvent,
)
from apps.payments.services import reconcile_pending_payments


@pytest.fixture
def d2_event(db):
    return Event.objects.create(
        slug='d2-ops-event',
        official_name='D2 OPS EVENT',
        short_name='D2 Ops',
        category='Workshop',
        registration_mode=Event.RegistrationMode.INDIVIDUAL,
        fee_paise=40000,
        capacity=10,
        is_published=True,
        is_registration_open=True,
    )


def _create_booking(email: str, phone: str, event: Event) -> Booking:
    user = User.objects.create_user(
        email=email,
        password='StrongPassword2027!',
        full_name='Secret Participant Name',
        phone=phone,
        is_verified=True,
    )
    b = Booking.objects.create(
        event=event,
        leader=user,
        booking_type=Event.RegistrationMode.INDIVIDUAL,
        status=Booking.Status.PENDING_PAYMENT,
        amount_paise=event.fee_paise,
        reservation_expires_at=timezone.now() + timedelta(minutes=7),
    )
    BookingMember.objects.create(
        booking=b,
        full_name='Secret Participant Name',
        email=email,
        phone=phone,
        college='REC',
        year_of_study='III Year',
        is_leader=True,
    )
    return b


@pytest.mark.django_db
def test_ops_alert_detects_missing_and_stale_reconciliation_all_categories_and_no_pii(settings, d2_event):
    """
    Tests 1, 2, 3, 11, 12: Detects all alert categories (including missing & stale reconciliation),
    bypasses EmailOutbox cleanly, and guarantees zero PII/secrets/order_ids/IPs in delivered notifications.
    """
    settings.EMAIL_PROVIDER = 'brevo'
    settings.EMAIL_PROVIDER_API_KEY = 'xkeysib-d2-secret-key-never-leak'
    settings.DEFAULT_FROM_EMAIL = 'Ops <ops@filmclubrec.edu>'
    settings.RAZORPAY_KEY_SECRET = 'rzp_secret_d2_never_leak'
    settings.OPS_ALERT_EMAILS = ['oncall.admin@filmclubrec.edu']
    settings.FRONTEND_URL = 'https://rec-film-fest-2027.onrender.com'

    now = timezone.now()
    # Missing reconciliation run while active registration open -> detected immediately
    sent_payloads: list[dict] = []

    def _capture_brevo(**kwargs):
        sent_payloads.append(kwargs['payload'])
        return {'messageId': '<d2-msg-1>'}

    with patch('apps.notifications.services._post_json', side_effect=_capture_brevo):
        first = run_ops_alert_check()

    assert first['status'] == 'sent'
    assert 'RECONCILIATION_STALE' in first['triggered_codes']
    assert len(sent_payloads) == 1

    # Add every remaining alert category with sensitive participant/gateway data to verify redaction
    b1 = _create_booking('pii.student@college.edu', '9123456789', d2_event)
    Booking.objects.filter(pk=b1.pk).update(status=Booking.Status.MANUAL_REVIEW_REQUIRED)

    b2 = _create_booking('pii.other@college.edu', '9988776655', d2_event)
    Booking.objects.filter(pk=b2.pk).update(
        status=Booking.Status.PAYMENT_UNCERTAIN,
        reservation_expires_at=now - timedelta(minutes=20),
    )
    p2 = Payment.objects.create(
        booking=b2,
        razorpay_order_id='order_SENSITIVE_D2_999',
        razorpay_payment_id='pay_SENSITIVE_D2_999',
        amount_paise=40000,
        currency='INR',
        status=Payment.Status.AUTHORIZED,
    )
    Payment.objects.filter(pk=p2.pk).update(created_at=now - timedelta(hours=14))

    PaymentOrderAttempt.objects.create(
        booking=b2,
        idempotency_key=f'{b2.booking_ref}:ambd2',
        amount_paise=40000,
        currency='INR',
        status=PaymentOrderAttempt.Status.AMBIGUOUS,
        expires_at=now - timedelta(minutes=2),
    )
    FinancialEvent.objects.create(
        event_type='refund.created',
        external_event_id='evt_d2_fin_1',
        gateway_entity_id='rfnd_SENSITIVE_1',
        resolution_status=FinancialEvent.ResolutionStatus.UNRESOLVED,
        summary='Unresolved notice for pii.other@college.edu',
    )
    WebhookEvent.objects.create(
        event_id='evt_d2_wh_fail',
        event_type='payment.captured',
        signature='wh_sig_secret_999',
        payload={'email': 'pii.student@college.edu'},
        processed=False,
        processing_error='Failed processing for pii.student@college.edu',
    )
    old_fail_run = ReconciliationRun.objects.create(
        trigger=ReconciliationRun.Trigger.SCHEDULED,
        status=ReconciliationRun.Status.FAILED,
        error_count=2,
        error_classifications=['TIMEOUT'],
    )
    ReconciliationRun.objects.filter(pk=old_fail_run.pk).update(
        started_at=now - timedelta(minutes=25),
        completed_at=now - timedelta(minutes=20),
    )
    ob = enqueue_email(
        recipient_email='pii.student@college.edu',
        subject='Delegate Pass',
        body_text='Pass details',
        template_key='BOOKING_CONFIRMED',
        dispatch_after_commit=False,
    )
    EmailOutbox.objects.filter(pk=ob.pk).update(
        status=EmailOutbox.Status.FAILED,
        attempts=5,
        max_attempts=5,
    )
    ob2 = enqueue_email(
        recipient_email='lease.student@college.edu',
        subject='Delegate Pass 2',
        body_text='Pass details 2',
        template_key='BOOKING_CONFIRMED',
        dispatch_after_commit=False,
    )
    EmailOutbox.objects.filter(pk=ob2.pk).update(
        status=EmailOutbox.Status.PROCESSING,
        locked_until=now - timedelta(minutes=3),
    )

    outbox_count_before = EmailOutbox.objects.count()
    sent_payloads.clear()
    with patch('apps.notifications.services._post_json', side_effect=_capture_brevo):
        # Clear RECONCILIATION_STALE cooldown just to verify stale timestamp message, or inspect new codes
        second = run_ops_alert_check()

    expected_new = {
        'MANUAL_REVIEW_REQUIRED',
        'UNRESOLVED_FINANCIAL_EVENTS',
        'AMBIGUOUS_ORDER_ATTEMPTS',
        'AUTHORIZED_PAYMENT_OVERDUE',
        'WEBHOOK_PROCESSING_FAILED',
        'RECONCILIATION_FAILED',
        'PAYMENT_UNCERTAIN_STALE',
        'OUTBOX_EXHAUSTED_RETRIES',
        'OUTBOX_EXPIRED_LEASES',
    }
    assert expected_new.issubset(set(second['triggered_codes']))
    # Ops alerts MUST NOT insert into EmailOutbox
    assert EmailOutbox.objects.count() == outbox_count_before

    rendered_mail = json.dumps(sent_payloads)
    for forbidden in (
        'pii.student@college.edu',
        'pii.other@college.edu',
        'Secret Participant Name',
        '9123456789',
        '9988776655',
        'order_SENSITIVE_D2_999',
        'pay_SENSITIVE_D2_999',
        'rfnd_SENSITIVE_1',
        'xkeysib-',
        'rzp_secret_',
        'wh_sig_secret',
    ):
        assert forbidden not in rendered_mail
    assert 'https://rec-film-fest-2027.onrender.com/' in rendered_mail
    assert 'Oldest Age:' in rendered_mail


@pytest.mark.django_db
def test_ops_alert_cooldown_escalation_resolution_and_recurrence(settings, d2_event):
    """Tests 4, 5, 6: Cooldown suppresses repeats, severity escalation bypasses cooldown, resolution resets state so recurrence notifies."""
    settings.EMAIL_PROVIDER = 'console'
    settings.OPS_ALERT_EMAILS = ['ops@filmclubrec.edu']
    settings.OPS_ALERT_COOLDOWN_MINUTES = 60

    # Seed clean recent reconciliation so only controlled alerts trigger
    ReconciliationRun.objects.create(
        trigger=ReconciliationRun.Trigger.SCHEDULED,
        status=ReconciliationRun.Status.SUCCEEDED,
        completed_at=timezone.now(),
    )

    b = _create_booking('esc@rec.edu', '9111111111', d2_event)
    Booking.objects.filter(pk=b.pk).update(status=Booking.Status.MANUAL_REVIEW_REQUIRED)

    # First run sends
    with patch('apps.payments.alerts._send_via_provider', return_value='ok') as mock_send:
        r1 = run_ops_alert_check(cooldown_minutes=60)
        assert r1['sent'] is True
        assert 'MANUAL_REVIEW_REQUIRED' in r1['triggered_codes']
        assert mock_send.call_count == 1

        # Second run inside cooldown is suppressed
        r2 = run_ops_alert_check(cooldown_minutes=60)
        assert r2['sent'] is False
        assert 'MANUAL_REVIEW_REQUIRED' in r2['suppressed_codes']
        assert mock_send.call_count == 1

        # Simulate severity escalation on OpsAlertState (WARNING -> CRITICAL inside cooldown!)
        OpsAlertState.objects.filter(alert_code='MANUAL_REVIEW_REQUIRED').update(
            last_severity='WARNING',
        )
        assert SEVERITY_RANK['CRITICAL'] > SEVERITY_RANK['WARNING']
        r3 = run_ops_alert_check(cooldown_minutes=60)
        assert r3['sent'] is True
        assert 'MANUAL_REVIEW_REQUIRED' in r3['triggered_codes']
        assert mock_send.call_count == 2

        # Resolve underlying issue -> clears state and resets cooldown
        Booking.objects.filter(pk=b.pk).update(status=Booking.Status.CONFIRMED)
        r4 = run_ops_alert_check(cooldown_minutes=60)
        assert r4['sent'] is False
        assert 'MANUAL_REVIEW_REQUIRED' in r4['resolved_codes']
        st = OpsAlertState.objects.get(alert_code='MANUAL_REVIEW_REQUIRED')
        assert st.is_active is False
        assert st.last_delivery_status == OpsAlertState.DeliveryStatus.RESOLVED

        # Issue reappears -> notifies immediately!
        Booking.objects.filter(pk=b.pk).update(status=Booking.Status.MANUAL_REVIEW_REQUIRED)
        r5 = run_ops_alert_check(cooldown_minutes=60)
        assert r5['sent'] is True
        assert 'MANUAL_REVIEW_REQUIRED' in r5['triggered_codes']
        assert mock_send.call_count == 3


@pytest.mark.django_db(transaction=True)
def test_concurrent_ops_alert_checks_prevent_duplicate_notifications(settings, d2_event):
    """Test 7: Advisory lock ensures two concurrent alert checks send once and second returns skipped_overlap."""
    settings.EMAIL_PROVIDER = 'console'
    settings.OPS_ALERT_EMAILS = ['ops@filmclubrec.edu']

    entered = threading.Event()
    release = threading.Event()
    send_count = {'n': 0}

    def _slow_send(**kwargs):
        send_count['n'] += 1
        return 'ok'

    def _slow_telemetry(*, now=None):
        entered.set()
        release.wait(timeout=5.0)
        return {
            'alerts': [
                {'code': 'MANUAL_REVIEW_REQUIRED', 'severity': 'CRITICAL', 'count': 1, 'oldest_age_minutes': 5.0}
            ]
        }

    def _worker():
        try:
            return run_ops_alert_check()
        finally:
            connections.close_all()

    with patch('apps.payments.alerts.build_payment_ops_telemetry', side_effect=_slow_telemetry), patch(
        'apps.payments.alerts._send_via_provider', side_effect=_slow_send
    ):
        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_worker)
            assert entered.wait(timeout=5.0)
            f2 = pool.submit(_worker)
            res2 = f2.result(timeout=5.0)
            release.set()
            res1 = f1.result(timeout=5.0)

    assert {res1['skipped_overlap'], res2['skipped_overlap']} == {False, True}
    assert send_count['n'] == 1


@pytest.mark.django_db
def test_ops_alert_delivery_failure_missing_config_db_outage_command_and_endpoint_auth(settings, d2_event):
    """
    Tests 8, 9, 10, 12: Handles Brevo failure safely without silent cooldown, missing config safely,
    DB outage safely, CLI command execution, and fail-closed / 403 auth on /api/internal/ops/alert-check/.
    """
    ReconciliationRun.objects.create(
        trigger=ReconciliationRun.Trigger.SCHEDULED,
        status=ReconciliationRun.Status.SUCCEEDED,
        completed_at=timezone.now(),
    )
    b = _create_booking('failcfg@rec.edu', '9222222222', d2_event)
    Booking.objects.filter(pk=b.pk).update(status=Booking.Status.MANUAL_REVIEW_REQUIRED)

    # Test 9: Missing OPS_ALERT_EMAILS fails safe and records SKIPPED_NO_CONFIG
    settings.OPS_ALERT_EMAILS = []
    no_cfg = run_ops_alert_check()
    assert no_cfg['status'] == 'skipped_no_config'
    assert OpsAlertState.objects.get(alert_code='MANUAL_REVIEW_REQUIRED').last_delivery_status == OpsAlertState.DeliveryStatus.SKIPPED_NO_CONFIG

    # Test 8a: Brevo HTTP error does NOT crash, records FAILED, and leaves cooldown unset so retries work
    settings.EMAIL_PROVIDER = 'brevo'
    settings.EMAIL_PROVIDER_API_KEY = 'xkeysib-test-only'
    settings.DEFAULT_FROM_EMAIL = 'Ops <ops@filmclubrec.edu>'
    settings.OPS_ALERT_EMAILS = ['ops@filmclubrec.edu']

    with patch('apps.notifications.services._post_json', side_effect=RuntimeError('Brevo HTTP 503: down')):
        err_res = run_ops_alert_check()
    assert err_res['status'] == 'delivery_failed'
    assert err_res['sent'] is False
    st = OpsAlertState.objects.get(alert_code='MANUAL_REVIEW_REQUIRED')
    assert st.last_delivery_status == OpsAlertState.DeliveryStatus.FAILED
    assert st.cooldown_until is None
    assert AuditLog.objects.filter(action='OPS_ALERT_DELIVERY_FAILED').exists()

    # Next run retries immediately because failed send did not start cooldown
    with patch('apps.notifications.services._post_json', return_value={'messageId': '<recovered-ok>'}):
        stdout = StringIO()
        call_command('ops_alert_check', stdout=stdout)
        cli_out = json.loads(stdout.getvalue())
    assert cli_out['sent'] is True
    assert OpsAlertState.objects.get(alert_code='MANUAL_REVIEW_REQUIRED').last_delivery_status == OpsAlertState.DeliveryStatus.SENT

    # Test 8b: Database outage is handled safely without raising unhandled exceptions
    with patch('apps.payments.alerts.build_payment_ops_telemetry', side_effect=DatabaseError('db down')), patch(
        'apps.payments.alerts._send_via_provider', return_value='ok'
    ) as mock_db_alert:
        db_res = run_ops_alert_check()
    assert db_res['status'] == 'db_unavailable'
    assert db_res['sent'] is True
    assert mock_db_alert.call_count == 1

    # Test 10: Internal HTTP endpoint auth (503 missing secret, 403 wrong secret, 200 valid secret)
    settings.INTERNAL_CRON_SECRET = ''
    assert APIClient().post('/api/internal/ops/alert-check/').status_code == 503
    settings.INTERNAL_CRON_SECRET = 'cron_secret_d2_strong_123'
    assert APIClient().post('/api/internal/ops/alert-check/', HTTP_X_CRON_SECRET='wrong').status_code == 403
    ok_res = APIClient().post('/api/internal/ops/alert-check/', HTTP_X_CRON_SECRET='cron_secret_d2_strong_123')
    assert ok_res.status_code == 200
    assert 'active_alert_codes' in ok_res.json()


@pytest.mark.django_db
def test_super_admin_proxy_diagnostics_redacts_ips_and_restricts_access():
    """Super Admin sees XFF hop structure (no full IPs); TECH_ADMIN does not see proxy_diagnostics; FINANCE/PARTICIPANT denied."""
    super_admin = User.objects.create_user(email='d2_sa@rec.edu', password='StrongPassword2027!', role=User.Role.SUPER_ADMIN, is_verified=True)
    tech_admin = User.objects.create_user(email='d2_tech@rec.edu', password='StrongPassword2027!', role=User.Role.TECH_ADMIN, is_verified=True)
    finance = User.objects.create_user(email='d2_fin@rec.edu', password='StrongPassword2027!', role=User.Role.FINANCE_ADMIN, is_verified=True)

    headers = {
        'HTTP_X_FORWARDED_FOR': '198.51.100.44, 172.16.0.10',
        'HTTP_CF_CONNECTING_IP': '198.51.100.44',
        'HTTP_X_FORWARDED_PROTO': 'https',
    }

    sa_cli = APIClient()
    sa_cli.force_authenticate(user=super_admin)
    sa_res = sa_cli.get('/api/admin/ops/health/', **headers)
    assert sa_res.status_code == 200
    sa_data = sa_res.json()
    assert sa_data['proxy_diagnostics']['configured_num_proxies'] is None
    assert sa_data['proxy_diagnostics']['configuration_status'] == 'unset_uses_drf_default'
    assert sa_data['proxy_diagnostics']['observed_headers']['x_forwarded_for_hop_count'] == 2
    assert sa_data['proxy_diagnostics']['observed_headers']['cf_connecting_ip_present'] is True
    assert sa_data['proxy_diagnostics']['observed_headers']['x_forwarded_proto'] == 'https'
    dumped = json.dumps(sa_data)
    assert '198.51.100.44' not in dumped
    assert '172.16.0.10' not in dumped

    tech_cli = APIClient()
    tech_cli.force_authenticate(user=tech_admin)
    tech_res = tech_cli.get('/api/admin/ops/health/', **headers)
    assert tech_res.status_code == 200
    assert 'proxy_diagnostics' not in tech_res.json()

    fin_cli = APIClient()
    fin_cli.force_authenticate(user=finance)
    assert fin_cli.get('/api/admin/ops/health/', **headers).status_code == 403


@pytest.mark.django_db
def test_partial_recipient_delivery_retry_cooldown_escalation_and_config_changes(settings, d2_event, tmp_path):
    """
    Phase D2.1A Tests 1, 2, 4:
    - 3 recipients configured, 2 succeed and 1 fails -> records PARTIAL with PII-free hashes.
    - Next run retries ONLY the failed recipient (never resending to successful recipients).
    - Once all succeed, status moves to SENT + cooldown suppresses all 3; escalation re-notifies all.
    - Adding a 4th recipient notifies ONLY the 4th; removing a failing recipient clears cleanly.
    """
    settings.EMAIL_PROVIDER = 'console'
    settings.OPS_DB_ALERT_STATE_FILE = str(tmp_path / 'db_outage_partial.json')
    settings.OPS_ALERT_EMAILS = [
        'ops1@filmclubrec.edu',
        'ops2@filmclubrec.edu',
        'ops3@filmclubrec.edu',
    ]

    ReconciliationRun.objects.create(
        trigger=ReconciliationRun.Trigger.SCHEDULED,
        status=ReconciliationRun.Status.SUCCEEDED,
        completed_at=timezone.now(),
    )
    b = _create_booking('partial@rec.edu', '9333333333', d2_event)
    Booking.objects.filter(pk=b.pk).update(status=Booking.Status.MANUAL_REVIEW_REQUIRED)

    sent_log: list[str] = []
    fail_targets = {'ops3@filmclubrec.edu'}

    def _selective_send(*, recipient_email, subject, body_text):
        if recipient_email in fail_targets:
            raise RuntimeError(f'Mailbox unavailable for {recipient_email}')
        sent_log.append(recipient_email)
        return f'msg-{len(sent_log)}'

    # Run 1: ops1 & ops2 succeed, ops3 fails -> PARTIAL
    with patch('apps.payments.alerts._send_via_provider', side_effect=_selective_send):
        r1 = run_ops_alert_check(cooldown_minutes=60)

    assert r1['status'] == 'partial'
    assert r1['sent'] is True
    assert r1['recipients_sent'] == 2
    assert r1['recipients_failed'] == 1
    assert sent_log == ['ops1@filmclubrec.edu', 'ops2@filmclubrec.edu']

    st = OpsAlertState.objects.get(alert_code='MANUAL_REVIEW_REQUIRED')
    assert st.last_delivery_status == OpsAlertState.DeliveryStatus.PARTIAL
    assert st.cooldown_until is None
    assert len(st.delivered_recipient_hashes) == 2
    # Zero plaintext emails in state error or delivered hashes
    assert 'ops3@filmclubrec.edu' not in st.last_delivery_error
    assert all('@' not in h for h in st.delivered_recipient_hashes)

    # Run 2 (retry while ops3 recovers): ONLY ops3 receives the retry!
    sent_log.clear()
    fail_targets.clear()
    with patch('apps.payments.alerts._send_via_provider', side_effect=_selective_send):
        r2 = run_ops_alert_check(cooldown_minutes=60)

    assert r2['status'] == 'sent'
    assert r2['recipients_attempted'] == 1
    assert r2['recipients_sent'] == 1
    assert sent_log == ['ops3@filmclubrec.edu']
    st.refresh_from_db()
    assert st.last_delivery_status == OpsAlertState.DeliveryStatus.SENT
    assert st.cooldown_until is not None
    assert len(st.delivered_recipient_hashes) == 3

    # Run 3 (within cooldown): all 3 suppressed -> 0 sends
    sent_log.clear()
    with patch('apps.payments.alerts._send_via_provider', side_effect=_selective_send):
        r3 = run_ops_alert_check(cooldown_minutes=60)
    assert r3['status'] == 'ok'
    assert r3['sent'] is False
    assert sent_log == []

    # Config change 1: Add a 4th admin -> notifies ONLY ops4 without spamming ops1..ops3
    settings.OPS_ALERT_EMAILS = [
        'ops1@filmclubrec.edu',
        'ops2@filmclubrec.edu',
        'ops3@filmclubrec.edu',
        'ops4@filmclubrec.edu',
    ]
    with patch('apps.payments.alerts._send_via_provider', side_effect=_selective_send):
        r4 = run_ops_alert_check(cooldown_minutes=60)
    assert r4['status'] == 'sent'
    assert r4['recipients_attempted'] == 1
    assert sent_log == ['ops4@filmclubrec.edu']

    # Escalation clears round & notifies all 4 active recipients
    sent_log.clear()
    OpsAlertState.objects.filter(alert_code='MANUAL_REVIEW_REQUIRED').update(last_severity='WARNING')
    with patch('apps.payments.alerts._send_via_provider', side_effect=_selective_send):
        r5 = run_ops_alert_check(cooldown_minutes=60)
    assert r5['status'] == 'sent'
    assert r5['recipients_sent'] == 4
    assert sorted(sent_log) == [
        'ops1@filmclubrec.edu',
        'ops2@filmclubrec.edu',
        'ops3@filmclubrec.edu',
        'ops4@filmclubrec.edu',
    ]

    # Config change 2: ops4 fails on a fresh recurrence, then ops4 is removed -> resolves cleanly to SENT
    Booking.objects.filter(pk=b.pk).update(status=Booking.Status.CONFIRMED)
    with patch('apps.payments.alerts._send_via_provider', side_effect=_selective_send):
        run_ops_alert_check(cooldown_minutes=60)
    Booking.objects.filter(pk=b.pk).update(status=Booking.Status.MANUAL_REVIEW_REQUIRED)
    sent_log.clear()
    fail_targets.add('ops4@filmclubrec.edu')
    with patch('apps.payments.alerts._send_via_provider', side_effect=_selective_send):
        r6 = run_ops_alert_check(cooldown_minutes=60)
    assert r6['status'] == 'partial'
    assert OpsAlertState.objects.get(alert_code='MANUAL_REVIEW_REQUIRED').last_delivery_status == OpsAlertState.DeliveryStatus.PARTIAL

    sent_log.clear()
    settings.OPS_ALERT_EMAILS = ['ops1@filmclubrec.edu', 'ops2@filmclubrec.edu', 'ops3@filmclubrec.edu']
    with patch('apps.payments.alerts._send_via_provider', side_effect=_selective_send):
        r7 = run_ops_alert_check(cooldown_minutes=60)
    assert r7['sent'] is False
    assert sent_log == []
    st.refresh_from_db()
    assert st.last_delivery_status == OpsAlertState.DeliveryStatus.SENT
    assert len(st.delivered_recipient_hashes) == 3


@pytest.mark.django_db(transaction=True)
def test_concurrent_partial_delivery_attempts_never_double_send(settings, d2_event, tmp_path):
    """
    Phase D2.1A Test 3: Two concurrent ops_alert_check executions when partial delivery occurs:
    advisory lock serializes delivery cleanly, leaving one partial pass and zero duplicate emails.
    """
    settings.EMAIL_PROVIDER = 'console'
    settings.OPS_DB_ALERT_STATE_FILE = str(tmp_path / 'db_outage_conc_partial.json')
    settings.OPS_ALERT_EMAILS = ['c1@filmclubrec.edu', 'c2@filmclubrec.edu']

    ReconciliationRun.objects.create(
        trigger=ReconciliationRun.Trigger.SCHEDULED,
        status=ReconciliationRun.Status.SUCCEEDED,
        completed_at=timezone.now(),
    )
    b = _create_booking('cpart@rec.edu', '9444444444', d2_event)
    Booking.objects.filter(pk=b.pk).update(status=Booking.Status.MANUAL_REVIEW_REQUIRED)

    entered = threading.Event()
    release = threading.Event()
    deliveries: list[str] = []

    def _slow_partial_send(*, recipient_email, subject, body_text):
        if recipient_email == 'c1@filmclubrec.edu':
            entered.set()
            release.wait(timeout=5.0)
            deliveries.append(recipient_email)
            return 'ok'
        raise RuntimeError('c2 SMTP temporary reject')

    def _worker():
        try:
            return run_ops_alert_check(cooldown_minutes=30)
        finally:
            connections.close_all()

    with patch('apps.payments.alerts._send_via_provider', side_effect=_slow_partial_send):
        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_worker)
            assert entered.wait(timeout=5.0)
            f2 = pool.submit(_worker)
            res2 = f2.result(timeout=5.0)
            release.set()
            res1 = f1.result(timeout=5.0)

    statuses = {res1['status'], res2['status']}
    assert statuses == {'partial', 'skipped_overlap'}
    assert deliveries == ['c1@filmclubrec.edu']
    st = OpsAlertState.objects.get(alert_code='MANUAL_REVIEW_REQUIRED')
    assert st.last_delivery_status == OpsAlertState.DeliveryStatus.PARTIAL
    assert len(st.delivered_recipient_hashes) == 1


@pytest.mark.django_db
def test_repeated_database_outage_checks_deduplicate_without_storm(settings, d2_event, tmp_path):
    """
    Phase D2.1A Test 5: Repeated DB outage checks deduplicate via shared cooldown file state,
    retry only failed recipients, clear on recovery, and never impact booking creation/payments.
    """
    settings.EMAIL_PROVIDER = 'console'
    settings.OPS_DB_ALERT_STATE_FILE = str(tmp_path / 'db_outage_state.json')
    settings.OPS_ALERT_EMAILS = ['dbops1@filmclubrec.edu', 'dbops2@filmclubrec.edu']

    sent: list[str] = []
    fail_second = {'flag': True}

    def _db_outage_send(*, recipient_email, subject, body_text):
        if fail_second['flag'] and recipient_email == 'dbops2@filmclubrec.edu':
            raise RuntimeError('Temporary failure')
        sent.append(recipient_email)
        return 'ok'

    with patch('apps.payments.alerts.build_payment_ops_telemetry', side_effect=DatabaseError('db down')), patch(
        'apps.payments.alerts._send_via_provider', side_effect=_db_outage_send
    ):
        r1 = run_ops_alert_check(cooldown_minutes=30)
        assert r1['status'] == 'db_unavailable'
        assert r1['delivery_status'] == 'db_unavailable_partial'
        assert sent == ['dbops1@filmclubrec.edu']

        # Repeat: retries ONLY dbops2, does not re-email dbops1
        sent.clear()
        fail_second['flag'] = False
        r2 = run_ops_alert_check(cooldown_minutes=30)
        assert r2['delivery_status'] == 'db_unavailable_notified'
        assert sent == ['dbops2@filmclubrec.edu']

        # Checks 3 and 4 during outage within cooldown: completely suppressed (no storm)
        sent.clear()
        r3 = run_ops_alert_check(cooldown_minutes=30)
        r4 = run_ops_alert_check(cooldown_minutes=30)
        assert r3['sent'] is False and r3['delivery_status'] == 'db_unavailable_suppressed_cooldown'
        assert r4['sent'] is False and r4['delivery_status'] == 'db_unavailable_suppressed_cooldown'
        assert sent == []

    # DB recovers -> clears outage cooldown marker so next outage notifies fresh
    ReconciliationRun.objects.create(
        trigger=ReconciliationRun.Trigger.SCHEDULED,
        status=ReconciliationRun.Status.SUCCEEDED,
        completed_at=timezone.now(),
    )
    run_ops_alert_check(cooldown_minutes=30)

    sent.clear()
    with patch('apps.payments.alerts.build_payment_ops_telemetry', side_effect=DatabaseError('db down again')), patch(
        'apps.payments.alerts._send_via_provider', side_effect=_db_outage_send
    ):
        r5 = run_ops_alert_check(cooldown_minutes=30)
    assert r5['sent'] is True
    assert len(sent) == 2

    # Alert failure cannot affect normal payment/booking workflows
    b = _create_booking('safe@rec.edu', '9555555555', d2_event)
    assert b.status == Booking.Status.PENDING_PAYMENT


@pytest.mark.django_db(transaction=True)
def test_concurrent_execution_of_three_scheduler_commands_and_failure_lock_cleanup(settings, d2_event, tmp_path):
    """
    Phase D2.1A Tests 6 & 7:
    - reconcile_payments, flush_email_outbox, and ops_alert_check execute concurrently using distinct
      advisory locks without blocking each other or deadlocking.
    - Mid-execution failures inside each command release advisory locks cleanly and HTTP cron endpoints return 503 on DB outage.
    """
    settings.EMAIL_PROVIDER = 'console'
    settings.RAZORPAY_KEY_ID = 'rzp_test_sched'
    settings.RAZORPAY_KEY_SECRET = 'sched_secret'
    settings.OPS_DB_ALERT_STATE_FILE = str(tmp_path / 'db_outage_sched.json')
    settings.OPS_ALERT_EMAILS = ['schedops@filmclubrec.edu']

    # Seed one item for each scheduler to process
    b = _create_booking('sched@rec.edu', '9666666666', d2_event)
    Payment.objects.create(
        booking=b,
        razorpay_order_id='order_SCHED_1',
        amount_paise=40000,
        currency='INR',
        status=Payment.Status.CREATED,
    )
    enqueue_email(
        recipient_email='sched@rec.edu',
        subject='Scheduler Email',
        body_text='Body',
        template_key='GENERIC',
        dispatch_after_commit=False,
    )

    barrier = threading.Barrier(3, timeout=8.0)

    def _run_reconcile():
        try:
            with patch(
                'apps.payments.services.fetch_order_payments',
                side_effect=lambda oid: (barrier.wait(), [{'id': 'pay_SCHED_1', 'status': 'captured', 'amount': 40000, 'currency': 'INR'}])[1],
            ):
                out = StringIO()
                call_command('reconcile_payments', stdout=out)
                return json.loads(out.getvalue())
        finally:
            connections.close_all()

    def _run_flush():
        try:
            with patch(
                'apps.notifications.services._send_via_provider',
                side_effect=lambda **kw: (barrier.wait(), 'msg-sched')[1],
            ):
                out = StringIO()
                call_command('flush_email_outbox', stdout=out)
                return json.loads(out.getvalue())
        finally:
            connections.close_all()

    def _run_alerts():
        try:
            with patch(
                'apps.payments.alerts._send_via_provider',
                side_effect=lambda **kw: (barrier.wait(), 'msg-alert')[1],
            ):
                out = StringIO()
                call_command('ops_alert_check', stdout=out)
                return json.loads(out.getvalue())
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=3) as pool:
        f_rec = pool.submit(_run_reconcile)
        f_fl = pool.submit(_run_flush)
        f_al = pool.submit(_run_alerts)
        res_rec = f_rec.result(timeout=10.0)
        res_fl = f_fl.result(timeout=10.0)
        res_al = f_al.result(timeout=10.0)

    assert res_rec['skipped_overlap'] is False and res_rec['confirmed'] == 1
    assert res_fl['skipped_overlap'] is False and res_fl['sent'] >= 1
    assert res_al['skipped_overlap'] is False

    # Test 7: Lock release after failures + HTTP cron 503 on DB outage
    with patch('apps.payments.services.Booking.objects.filter', side_effect=RuntimeError('boom reconcile')):
        with pytest.raises(RuntimeError):
            reconcile_pending_payments()
    # Immediately re-run: advisory lock must have been released cleanly
    rec_after = reconcile_pending_payments()
    assert rec_after['skipped_overlap'] is False

    with patch('apps.notifications.services.EmailOutbox.objects.filter', side_effect=RuntimeError('boom outbox')):
        with pytest.raises(RuntimeError):
            flush_email_outbox()
    fl_after = flush_email_outbox()
    assert fl_after['skipped_overlap'] is False

    with patch('apps.payments.alerts.build_payment_ops_telemetry', side_effect=RuntimeError('boom alerts')):
        with pytest.raises(RuntimeError):
            run_ops_alert_check()
    al_after = run_ops_alert_check()
    assert al_after['skipped_overlap'] is False

    settings.INTERNAL_CRON_SECRET = 'cron_secret_d21a'
    with patch('apps.payments.views.reconcile_pending_payments', side_effect=DatabaseError('db down')):
        assert APIClient().post('/api/internal/payments/reconcile/', HTTP_X_CRON_SECRET='cron_secret_d21a').status_code == 503
    with patch('apps.notifications.views.flush_email_outbox', side_effect=DatabaseError('db down')):
        assert APIClient().post('/api/internal/outbox/flush/', HTTP_X_CRON_SECRET='cron_secret_d21a').status_code == 503

