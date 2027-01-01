import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from unittest.mock import patch

import pytest
from django.db import DatabaseError, connections, transaction
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.bookings.models import Booking
from apps.events.models import Event
from apps.notifications.models import EmailOutbox
from apps.notifications.services import enqueue_email
from apps.payments.models import (
    FinancialEvent,
    Payment,
    PaymentOrderAttempt,
    ReconciliationRun,
    WebhookEvent,
)
from apps.payments.services import reconcile_pending_payments
from apps.tickets.models import Ticket


@pytest.fixture
def phase_c_event(db):
    return Event.objects.create(
        slug='phase-c-ops-event',
        official_name='PHASE C FESTIVAL CUT',
        short_name='Phase C',
        category='Screening',
        registration_mode=Event.RegistrationMode.INDIVIDUAL,
        fee_paise=35000,
        capacity=5,
        capacity_unit=Event.CapacityUnit.BOOKINGS,
        is_published=True,
        is_registration_open=True,
    )


def _book(user: User, event_slug: str, phone: str = '9876500001') -> Booking:
    cli = APIClient()
    cli.force_authenticate(user=user)
    res = cli.post(
        '/api/bookings/',
        {
            'event_slug': event_slug,
            'members': [
                {
                    'full_name': user.full_name or 'Phase C User',
                    'email': user.email,
                    'phone': phone,
                    'college': 'REC',
                    'year_of_study': 'IV Year',
                    'is_leader': True,
                }
            ],
        },
        format='json',
    )
    assert res.status_code == 201, res.content
    return Booking.objects.get(pk=res.json()['id'])


@pytest.mark.django_db(transaction=True)
def test_reconciliation_success_failure_interrupted_recovery_and_telemetry_isolation(settings, phase_c_event):
    """
    Tests 1, 2, 4: Successful run telemetry, gateway error & unhandled failure telemetry,
    interrupted RUNNING worker cleanup, and isolation ensuring telemetry DB errors never roll back confirmed bookings.
    """
    settings.RAZORPAY_KEY_ID = 'rzp_test_pc_reconcile'
    settings.RAZORPAY_KEY_SECRET = 'pc_reconcile_secret'

    # 1. Interrupted earlier worker run still marked RUNNING
    stale_running = ReconciliationRun.objects.create(
        trigger=ReconciliationRun.Trigger.SCHEDULED,
        status=ReconciliationRun.Status.RUNNING,
        worker_id='crashed-pod-1',
    )

    u1 = User.objects.create_user(email='pc_ok@rec.edu', password='StrongPassword2027!', is_verified=True)
    b1 = _book(u1, phase_c_event.slug, '9876500002')
    Payment.objects.create(
        booking=b1,
        razorpay_order_id='order_PC_REC_1',
        amount_paise=35000,
        currency='INR',
        status=Payment.Status.CREATED,
    )

    with patch(
        'apps.payments.services.fetch_order_payments',
        return_value=[{'id': 'pay_PC_REC_1', 'status': 'captured', 'amount': 35000, 'currency': 'INR'}],
    ):
        stats = reconcile_pending_payments(older_than_minutes=0, max_bookings=20, trigger=ReconciliationRun.Trigger.SCHEDULED)

    assert stats['confirmed'] == 1
    assert stats['errors'] == 0
    stale_running.refresh_from_db()
    assert stale_running.status == ReconciliationRun.Status.FAILED
    assert 'WORKER_INTERRUPTED' in stale_running.error_classifications

    ok_run = ReconciliationRun.objects.filter(status=ReconciliationRun.Status.SUCCEEDED).first()
    assert ok_run is not None
    assert ok_run.trigger == ReconciliationRun.Trigger.SCHEDULED
    assert ok_run.checked_count >= 1
    assert ok_run.confirmed_count == 1
    assert ok_run.completed_at is not None

    # 2a. Gateway error inside run records FAILED telemetry + safe classification
    u2 = User.objects.create_user(email='pc_err@rec.edu', password='StrongPassword2027!', is_verified=True)
    b2 = _book(u2, phase_c_event.slug, '9876500003')
    Payment.objects.create(
        booking=b2,
        razorpay_order_id='order_PC_ERR_1',
        amount_paise=35000,
        currency='INR',
        status=Payment.Status.CREATED,
    )
    with patch('apps.payments.services.fetch_order_payments', side_effect=TimeoutError('gateway timed out')):
        err_stats = reconcile_pending_payments(older_than_minutes=0, trigger=ReconciliationRun.Trigger.ADMIN)
    assert err_stats['errors'] == 1
    fail_run = ReconciliationRun.objects.filter(status=ReconciliationRun.Status.FAILED).order_by('-started_at').first()
    assert fail_run is not None
    assert fail_run.error_count == 1
    assert 'TIMEOUTERROR' in fail_run.error_classifications

    # 2b. Telemetry save failure must NEVER roll back a confirmed booking!
    u3 = User.objects.create_user(email='pc_iso@rec.edu', password='StrongPassword2027!', is_verified=True)
    b3 = _book(u3, phase_c_event.slug, '9876500004')
    Payment.objects.create(
        booking=b3,
        razorpay_order_id='order_PC_ISO_1',
        amount_paise=35000,
        currency='INR',
        status=Payment.Status.CREATED,
    )
    with patch(
        'apps.payments.services.fetch_order_payments',
        return_value=[{'id': 'pay_PC_ISO_1', 'status': 'captured', 'amount': 35000, 'currency': 'INR'}],
    ), patch(
        'apps.payments.services.ReconciliationRun.objects.filter',
        side_effect=DatabaseError('telemetry write hiccup'),
    ):
        # Delete the prior open order error row first so only b3 runs cleanly
        Payment.objects.filter(booking=b2).update(status=Payment.Status.FAILED)
        iso_stats = reconcile_pending_payments(older_than_minutes=0)
    assert iso_stats['confirmed'] == 1
    b3.refresh_from_db()
    assert b3.status == Booking.Status.CONFIRMED
    assert Ticket.objects.filter(booking=b3).count() == 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_reconciliation_runs_skip_overlap_and_release_advisory_lock(phase_c_event):
    """Test 3: Second concurrent worker skips safely without corrupting the active run and advisory lock cleans up."""
    u = User.objects.create_user(email='pc_overlap@rec.edu', password='StrongPassword2027!', is_verified=True)
    b = _book(u, phase_c_event.slug, '9876500005')
    Payment.objects.create(
        booking=b,
        razorpay_order_id='order_PC_OVLP_1',
        amount_paise=35000,
        currency='INR',
        status=Payment.Status.CREATED,
    )

    entered = threading.Event()
    release = threading.Event()

    def _slow_fetch(order_id):
        entered.set()
        release.wait(timeout=5.0)
        return []

    def _run_worker(trigger_name: str):
        try:
            return reconcile_pending_payments(older_than_minutes=0, trigger=trigger_name)
        finally:
            connections.close_all()

    with patch('apps.payments.services.fetch_order_payments', side_effect=_slow_fetch):
        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_run_worker, ReconciliationRun.Trigger.SCHEDULED)
            assert entered.wait(timeout=5.0)
            f2 = pool.submit(_run_worker, ReconciliationRun.Trigger.ADMIN)
            r2 = f2.result(timeout=5.0)
            release.set()
            r1 = f1.result(timeout=5.0)

    assert {r1['skipped_overlap'], r2['skipped_overlap']} == {False, True}
    assert ReconciliationRun.objects.filter(status=ReconciliationRun.Status.SKIPPED_OVERLAP).exists()

    # Subsequent run acquires the released advisory lock cleanly
    with patch('apps.payments.services.fetch_order_payments', return_value=[]):
        r3 = reconcile_pending_payments(older_than_minutes=0)
    assert r3['skipped_overlap'] is False


@pytest.mark.django_db
def test_ops_health_rbac_thresholds_authorized_age_webhooks_outbox_and_no_pii(phase_c_event):
    """
    Tests 5, 6, 7, 8, 9, 10: Admin/Finance/Tech visibility vs Coordinator/Participant/Volunteer denial,
    all operational alert thresholds (AUTHORIZED >12h, unresolved events, failed webhooks, exhausted outbox, stale uncertain, stale reconcile).
    """
    participant = User.objects.create_user(email='pc_part@rec.edu', password='StrongPassword2027!', role=User.Role.PARTICIPANT, is_verified=True)
    volunteer = User.objects.create_user(email='pc_vol@rec.edu', password='StrongPassword2027!', role=User.Role.VOLUNTEER, is_verified=True)
    coord = User.objects.create_user(email='pc_coord@rec.edu', password='StrongPassword2027!', role=User.Role.EVENT_COORDINATOR, is_verified=True)
    phase_c_event.assigned_coordinators.add(coord)
    finance = User.objects.create_user(email='pc_fin@rec.edu', password='StrongPassword2027!', role=User.Role.FINANCE_ADMIN, is_verified=True)
    tech = User.objects.create_user(email='pc_tech@rec.edu', password='StrongPassword2027!', role=User.Role.TECH_ADMIN, is_verified=True)
    super_admin = User.objects.create_user(email='pc_super@rec.edu', password='StrongPassword2027!', role=User.Role.SUPER_ADMIN, is_verified=True)

    now = timezone.now()

    # 1. MANUAL_REVIEW_REQUIRED booking
    b_mr = _book(participant, phase_c_event.slug, '9876500010')
    Booking.objects.filter(pk=b_mr.pk).update(status=Booking.Status.MANUAL_REVIEW_REQUIRED)

    # 2. PAYMENT_UNCERTAIN > 10m + AUTHORIZED payment > 12h (with no Ticket issued)
    u_auth = User.objects.create_user(email='pc_auth14h@rec.edu', password='StrongPassword2027!', is_verified=True)
    b_auth = _book(u_auth, phase_c_event.slug, '9876500011')
    Booking.objects.filter(pk=b_auth.pk).update(
        status=Booking.Status.PAYMENT_UNCERTAIN,
        reservation_expires_at=now - timedelta(minutes=25),
    )
    p_auth = Payment.objects.create(
        booking=b_auth,
        razorpay_order_id='order_AUTH_OLD_14H',
        razorpay_payment_id='pay_AUTH_OLD_14H',
        amount_paise=35000,
        currency='INR',
        status=Payment.Status.AUTHORIZED,
    )
    Payment.objects.filter(pk=p_auth.pk).update(created_at=now - timedelta(hours=14))
    assert Ticket.objects.filter(booking=b_auth).count() == 0

    # 3. AMBIGUOUS order attempt + UNRESOLVED FinancialEvent + Failed Webhook + Stale Reconcile
    PaymentOrderAttempt.objects.create(
        booking=b_auth,
        idempotency_key=f'{b_auth.booking_ref}:pc_amb1',
        amount_paise=35000,
        currency='INR',
        status=PaymentOrderAttempt.Status.AMBIGUOUS,
        last_error_classification='TIMEOUT',
        expires_at=now - timedelta(minutes=5),
    )
    FinancialEvent.objects.create(
        event_type='refund.created',
        external_event_id='evt_pc_unres_1',
        gateway_entity_id='rfnd_pc_1',
        resolution_status=FinancialEvent.ResolutionStatus.UNRESOLVED,
        summary='Unresolved auto-refund from gateway.',
    )
    WebhookEvent.objects.create(
        event_id='evt_pc_wh_fail_1',
        event_type='payment.captured',
        signature='sig_must_not_expose',
        payload={'secret_email': 'pc_part@rec.edu'},
        processed=False,
        processing_error='Temporary DB failure for pc_part@rec.edu',
    )
    old_run = ReconciliationRun.objects.create(
        trigger=ReconciliationRun.Trigger.SCHEDULED,
        status=ReconciliationRun.Status.SUCCEEDED,
    )
    ReconciliationRun.objects.filter(pk=old_run.pk).update(
        started_at=now - timedelta(minutes=30),
        completed_at=now - timedelta(minutes=25),
    )

    # 4. Outbox exhausted retries & expired lease
    ob_exh = enqueue_email(
        recipient_email='secret.outbox@rec.edu',
        subject='Hidden Outbox',
        body_text='Hidden body',
        template_key='TEST',
        dispatch_after_commit=False,
    )
    EmailOutbox.objects.filter(pk=ob_exh.pk).update(
        status=EmailOutbox.Status.FAILED,
        attempts=5,
        max_attempts=5,
    )
    ob_exp = enqueue_email(
        recipient_email='secret.lease@rec.edu',
        subject='Hidden Outbox 2',
        body_text='Hidden body 2',
        template_key='TEST',
        dispatch_after_commit=False,
    )
    EmailOutbox.objects.filter(pk=ob_exp.pk).update(
        status=EmailOutbox.Status.PROCESSING,
        locked_until=now - timedelta(minutes=5),
    )

    # Denied roles check
    ops_urls = [
        '/api/admin/payments/health/',
        '/api/admin/payments/authorized/',
        '/api/admin/payments/webhooks/failed/',
        '/api/admin/payments/reconciliation-runs/',
    ]
    for url in ops_urls:
        assert APIClient().get(url).status_code in {401, 403}
        for denied in (participant, volunteer, coord):
            c = APIClient()
            c.force_authenticate(user=denied)
            assert c.get(url).status_code == 403

    # Authorized roles check + alert & no-PII checks
    for allowed in (finance, tech, super_admin):
        c = APIClient()
        c.force_authenticate(user=allowed)

        h_res = c.get('/api/admin/payments/health/')
        assert h_res.status_code == 200
        h = h_res.json()
        alert_codes = {a['code']: a['severity'] for a in h['alerts']}
        assert alert_codes['MANUAL_REVIEW_REQUIRED'] == 'CRITICAL'
        assert alert_codes['UNRESOLVED_FINANCIAL_EVENTS'] == 'CRITICAL'
        assert alert_codes['AMBIGUOUS_ORDER_ATTEMPTS'] == 'CRITICAL'
        assert alert_codes['AUTHORIZED_PAYMENT_OVERDUE'] == 'HIGH'
        assert alert_codes['WEBHOOK_PROCESSING_FAILED'] == 'CRITICAL'
        assert alert_codes['RECONCILIATION_STALE'] == 'CRITICAL'
        assert alert_codes['PAYMENT_UNCERTAIN_STALE'] == 'WARNING'
        assert alert_codes['OUTBOX_EXHAUSTED_RETRIES'] == 'WARNING'
        assert alert_codes['OUTBOX_EXPIRED_LEASES'] == 'WARNING'
        assert h['authorized_payments']['over_12h_count'] == 1
        assert h['authorized_payments']['oldest_age_hours'] >= 13.9

        auth_res = c.get('/api/admin/payments/authorized/')
        assert auth_res.status_code == 200
        row = auth_res.json()['results'][0]
        assert row['razorpay_payment_id'] == 'pay_AUTH_OLD_14H'
        assert row['over_12h'] is True
        assert row['hours_until_72h_refund'] < 59.0

        wh_res = c.get('/api/admin/payments/webhooks/failed/')
        assert wh_res.status_code == 200
        dumped_wh = json.dumps(wh_res.json())
        assert 'sig_must_not_expose' not in dumped_wh
        assert 'pc_part@rec.edu' not in dumped_wh
        assert '[REDACTED_EMAIL]' in dumped_wh

        runs_res = c.get('/api/admin/payments/reconciliation-runs/')
        assert runs_res.status_code == 200
        assert runs_res.json()['count'] >= 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_http_sync_payment_requests_never_duplicate_tickets_or_emails(settings, phase_c_event):
    """
    Tests 11, 12, 13: Real PostgreSQL multi-thread HTTP test hitting POST /api/bookings/<id>/sync-payment/
    concurrently (including a delayed stale response thread and a concurrent non-owner probe).
    """
    settings.RAZORPAY_KEY_ID = 'rzp_test_pc_sync_conc'
    settings.RAZORPAY_KEY_SECRET = 'pc_sync_conc_secret'

    owner = User.objects.create_user(email='pc_sync_own@rec.edu', password='StrongPassword2027!', is_verified=True)
    intruder = User.objects.create_user(email='pc_sync_int@rec.edu', password='StrongPassword2027!', is_verified=True)
    booking = _book(owner, phase_c_event.slug, '9876500099')
    Payment.objects.create(
        booking=booking,
        razorpay_order_id='order_PC_SYNC_CONC',
        amount_paise=35000,
        currency='INR',
        status=Payment.Status.CREATED,
        reservation_generation=1,
    )

    from apps.payments import services as payment_services

    barrier = threading.Barrier(4)
    captured_committed = threading.Event()
    call_idx = {'n': 0}
    idx_lock = threading.Lock()
    real_confirm_locked_booking = payment_services._confirm_locked_booking

    def _confirm_and_signal(*args, **kwargs):
        result = real_confirm_locked_booking(*args, **kwargs)
        transaction.on_commit(captured_committed.set)
        return result

    def _racy_gateway_payments(order_id):
        with idx_lock:
            call_idx['n'] += 1
            idx = call_idx['n']
        # Thread 1 sees captured immediately; other threads wait until the captured
        # confirmation commits, then return a delayed stale failed payload.
        if idx == 1:
            return [
                {'id': 'pay_PC_SYNC_CONC', 'status': 'captured', 'amount': 35000, 'currency': 'INR', 'method': 'upi'}
            ]
        assert captured_committed.wait(timeout=5.0), 'Timed out waiting for captured confirmation commit.'
        return [{'id': 'pay_PC_SYNC_OLD_FAIL', 'status': 'failed', 'error_description': 'late fail noise'}]

    def _owner_sync():
        try:
            c = APIClient()
            c.force_authenticate(user=owner)
            barrier.wait(timeout=5.0)
            return c.post(f'/api/bookings/{booking.id}/sync-payment/', {}, format='json')
        finally:
            connections.close_all()

    def _intruder_sync():
        try:
            c = APIClient()
            c.force_authenticate(user=intruder)
            barrier.wait(timeout=5.0)
            return c.post(f'/api/bookings/{booking.id}/sync-payment/', {}, format='json')
        finally:
            connections.close_all()

    with patch('apps.payments.services._confirm_locked_booking', side_effect=_confirm_and_signal), patch(
        'apps.payments.services.fetch_order_payments', side_effect=_racy_gateway_payments
    ), patch(
        'apps.payments.services.create_razorpay_order',
        side_effect=AssertionError('Concurrent sync-payment must NEVER create orders!'),
    ):
        with ThreadPoolExecutor(max_workers=4) as pool:
            f1 = pool.submit(_owner_sync)
            f2 = pool.submit(_owner_sync)
            f3 = pool.submit(_owner_sync)
            f4 = pool.submit(_intruder_sync)
            owner_responses = [f1.result(timeout=10.0), f2.result(timeout=10.0), f3.result(timeout=10.0)]
            intruder_response = f4.result(timeout=10.0)

    assert intruder_response.status_code == 403
    for r in owner_responses:
        assert r.status_code == 200
        assert r.json()['booking']['status'] == Booking.Status.CONFIRMED

    booking.refresh_from_db()
    assert booking.status == Booking.Status.CONFIRMED
    assert booking.reservation_generation == 1
    assert Payment.objects.filter(booking=booking).count() == 1
    assert Payment.objects.get(booking=booking).status == Payment.Status.CAPTURED
    assert Ticket.objects.filter(booking=booking).count() == 1
    assert EmailOutbox.objects.filter(booking=booking, template_key='BOOKING_CONFIRMED').count() == 1

