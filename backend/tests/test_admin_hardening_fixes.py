import csv
import io
from datetime import timedelta
from unittest.mock import patch

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.bookings.models import Booking, BookingMember
from apps.bookings.views import FINANCE_REDACTED_AUDIT_ACTIONS
from apps.events.models import Event
from apps.notifications.services import _send_via_provider
from apps.payments.alerts import run_ops_alert_check
from apps.payments.models import (
    FinancialEvent,
    Payment,
    ReconciliationRun,
    WebhookEvent,
)
from apps.payments.ops import build_payment_ops_telemetry
from apps.payments.services import reconcile_single_booking_outside_lock
from apps.tickets.models import Ticket


@pytest.fixture
def hardening_bundle(db):
    ev = Event.objects.create(
        slug='hardening-event',
        official_name='HARDENING FESTIVAL CUT',
        short_name='Hardening',
        category='Screening',
        registration_mode=Event.RegistrationMode.TEAM,
        fee_paise=50000,
        currency='INR',
        capacity=10,
        capacity_unit=Event.CapacityUnit.BOOKINGS,
        is_published=True,
        is_registration_open=True,
    )
    super_admin = User.objects.create_user(
        email='hardening-super@rec.edu', password='StrongPassword2027!', role=User.Role.SUPER_ADMIN, is_verified=True
    )
    tech_admin = User.objects.create_user(
        email='hardening-tech@rec.edu', password='StrongPassword2027!', role=User.Role.TECH_ADMIN, is_verified=True
    )
    finance_admin = User.objects.create_user(
        email='hardening-finance@rec.edu', password='StrongPassword2027!', role=User.Role.FINANCE_ADMIN, is_verified=True
    )
    coordinator = User.objects.create_user(
        email='hardening-coord@rec.edu', password='StrongPassword2027!', role=User.Role.EVENT_COORDINATOR, is_verified=True
    )
    ev.assigned_coordinators.add(coordinator)
    participant = User.objects.create_user(
        email='hardening-part@rec.edu', password='StrongPassword2027!', full_name='Lead Student', phone='9876543210', is_verified=True
    )
    bare_staff = User.objects.create_user(
        email='hardening-barestaff@rec.edu',
        password='StrongPassword2027!',
        role=User.Role.PARTICIPANT,
        is_staff=True,
        is_verified=True,
    )
    booking = Booking.objects.create(
        event=ev,
        leader=participant,
        team_name='Team Alpha',
        booking_type=Event.RegistrationMode.TEAM,
        status=Booking.Status.PENDING_PAYMENT,
        amount_paise=50000,
        currency='INR',
        reservation_expires_at=timezone.now() + timedelta(minutes=10),
        reservation_generation=1,
    )
    BookingMember.objects.create(
        booking=booking,
        full_name='Lead Student',
        email=participant.email,
        phone='9876543210',
        college='REC',
        is_leader=True,
    )
    payment = Payment.objects.create(
        booking=booking,
        razorpay_order_id='order_HARDEN_001',
        razorpay_payment_id='pay_HARDEN_SECRET_999',
        amount_paise=50000,
        currency='INR',
        status=Payment.Status.CAPTURED,
        reservation_generation=1,
    )
    return {
        'event': ev,
        'super_admin': super_admin,
        'tech_admin': tech_admin,
        'finance_admin': finance_admin,
        'coordinator': coordinator,
        'participant': participant,
        'bare_staff': bare_staff,
        'booking': booking,
        'payment': payment,
    }


@pytest.mark.django_db
def test_csv_export_redacts_payment_id_for_coordinators_and_preserves_for_finance_roles(hardening_bundle):
    coord_client = APIClient()
    coord_client.force_authenticate(user=hardening_bundle['coordinator'])
    coord_resp = coord_client.get('/api/admin/bookings/export.csv')
    assert coord_resp.status_code == 200
    coord_text = coord_resp.content.decode('utf-8')
    coord_rows = list(csv.reader(io.StringIO(coord_text)))
    assert 'Payment ID' not in coord_rows[0]
    assert 'pay_HARDEN_SECRET_999' not in coord_text

    for role_key in ('finance_admin', 'tech_admin', 'super_admin'):
        client = APIClient()
        client.force_authenticate(user=hardening_bundle[role_key])
        resp = client.get('/api/admin/bookings/export.csv')
        assert resp.status_code == 200
        text = resp.content.decode('utf-8')
        rows = list(csv.reader(io.StringIO(text)))
        assert 'Payment ID' in rows[0]
        assert 'pay_HARDEN_SECRET_999' in text


@pytest.mark.django_db
@pytest.mark.parametrize(
    'gw_amount,gw_currency,expected_event_type,expected_action',
    [
        (40000, 'INR', 'reconciliation.amount_mismatch', 'RECONCILIATION_AMOUNT_MISMATCH_MANUAL_REVIEW'),
        (50000, 'USD', 'reconciliation.currency_mismatch', 'RECONCILIATION_CURRENCY_MISMATCH_MANUAL_REVIEW'),
    ],
)
def test_reconcile_captured_mismatch_creates_idempotent_manual_review_exception(
    hardening_bundle, gw_amount, gw_currency, expected_event_type, expected_action
):
    ev = hardening_bundle['event']
    part = hardening_bundle['participant']
    booking = Booking.objects.create(
        event=ev,
        leader=User.objects.create_user(email=f'mm-{expected_event_type}@rec.edu', password='StrongPassword2027!', is_verified=True),
        booking_type=Event.RegistrationMode.TEAM,
        status=Booking.Status.PENDING_PAYMENT,
        amount_paise=50000,
        currency='INR',
        reservation_expires_at=timezone.now() + timedelta(minutes=10),
        reservation_generation=1,
    )
    payment = Payment.objects.create(
        booking=booking,
        razorpay_order_id=f'order_MM_{gw_amount}_{gw_currency}',
        amount_paise=50000,
        currency='INR',
        status=Payment.Status.CREATED,
        reservation_generation=1,
    )
    captured_payload = [
        {
            'id': f'pay_MM_{gw_amount}_{gw_currency}',
            'status': 'captured',
            'amount': gw_amount,
            'currency': gw_currency,
            'method': 'upi',
        }
    ]

    with patch('apps.payments.services.fetch_order_payments', return_value=captured_payload):
        stats_first = reconcile_single_booking_outside_lock(booking_id=booking.id)
        stats_second = reconcile_single_booking_outside_lock(booking_id=booking.id)

    booking.refresh_from_db()
    payment.refresh_from_db()
    assert stats_first['manual_review'] == 1
    assert stats_first['confirmed'] == 0
    assert stats_second['manual_review'] == 0
    assert booking.status == Booking.Status.MANUAL_REVIEW_REQUIRED
    assert payment.status == Payment.Status.MANUAL_REVIEW
    assert not Ticket.objects.filter(booking=booking).exists()
    assert FinancialEvent.objects.filter(booking=booking, event_type=expected_event_type).count() == 1
    assert AuditLog.objects.filter(target_id=str(booking.id), action=expected_action).count() == 1

    # Ensure dashboard alerts surface it cleanly
    telemetry = build_payment_ops_telemetry()
    alert_codes = {a['code'] for a in telemetry['alerts']}
    assert 'MANUAL_REVIEW_REQUIRED' in alert_codes
    assert 'UNRESOLVED_FINANCIAL_EVENTS' in alert_codes


@pytest.mark.django_db
def test_reconcile_matching_capture_still_confirms_normally(hardening_bundle):
    ev = hardening_bundle['event']
    u = User.objects.create_user(email='match-ok@rec.edu', password='StrongPassword2027!', is_verified=True)
    booking = Booking.objects.create(
        event=ev,
        leader=u,
        booking_type=Event.RegistrationMode.TEAM,
        status=Booking.Status.PENDING_PAYMENT,
        amount_paise=50000,
        currency='INR',
        reservation_expires_at=timezone.now() + timedelta(minutes=10),
        reservation_generation=1,
    )
    Payment.objects.create(
        booking=booking,
        razorpay_order_id='order_MATCH_OK',
        amount_paise=50000,
        currency='INR',
        status=Payment.Status.CREATED,
        reservation_generation=1,
    )
    with patch(
        'apps.payments.services.fetch_order_payments',
        return_value=[{'id': 'pay_MATCH_OK', 'status': 'captured', 'amount': 50000, 'currency': 'INR', 'method': 'upi'}],
    ):
        stats = reconcile_single_booking_outside_lock(booking_id=booking.id)

    booking.refresh_from_db()
    assert stats['confirmed'] == 1
    assert booking.status == Booking.Status.CONFIRMED
    assert Ticket.objects.filter(booking=booking).count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize('provider', ['brevo', 'resend'])
def test_ops_alert_bypasses_preview_allowlist_while_normal_emails_remain_restricted(settings, hardening_bundle, provider):
    settings.EMAIL_PROVIDER = provider
    settings.EMAIL_PROVIDER_API_KEY = 'test-key-123456'
    settings.DEFAULT_FROM_EMAIL = 'festival@rec.edu'
    settings.EMAIL_ALLOWED_RECIPIENTS = ['allowed-student@rajalakshmi.edu.in']
    settings.OPS_ALERT_EMAILS = ['ops-lead@external-admin.edu']

    # Normal application email MUST remain blocked
    with pytest.raises(RuntimeError, match='EMAIL_ALLOWED_RECIPIENTS'):
        _send_via_provider(
            recipient_email='blocked-participant@external.edu',
            subject='Test',
            body_text='Body',
        )

    # Create an active alert condition
    hardening_bundle['booking'].status = Booking.Status.MANUAL_REVIEW_REQUIRED
    hardening_bundle['booking'].save(update_fields=['status'])

    with patch('apps.notifications.services._post_json', return_value={'messageId': 'msg-1', 'id': 'msg-1'}) as mock_post:
        res = run_ops_alert_check(cooldown_minutes=30)

    assert res['sent'] is True
    assert res['delivery_status'] == 'sent'
    assert res['recipients_sent'] == 1
    assert mock_post.call_count == 1


@pytest.mark.django_db
def test_webhook_error_review_lifecycle_preserves_evidence_and_financial_alerts(hardening_bundle):
    fin_client = APIClient()
    fin_client.force_authenticate(user=hardening_bundle['finance_admin'])
    coord_client = APIClient()
    coord_client.force_authenticate(user=hardening_bundle['coordinator'])

    unproc = WebhookEvent.objects.create(
        event_id='evt_UNPROC_1',
        event_type='payment.captured',
        signature='sig_1',
        payload={},
        processed=False,
        processing_error='',
    )
    handled_err = WebhookEvent.objects.create(
        event_id='evt_HANDLED_ERR_1',
        event_type='payment.captured',
        signature='sig_2',
        payload={},
        processed=True,
        processing_error='Amount mismatch rejected safely.',
    )
    FinancialEvent.objects.create(
        webhook_event=handled_err,
        booking=hardening_bundle['booking'],
        external_event_id='fin_HANDLED_ERR_1',
        event_type='payment.captured',
        resolution_status=FinancialEvent.ResolutionStatus.UNRESOLVED,
        summary='Unresolved mismatch awaits finance review.',
    )

    # Coordinator forbidden
    assert coord_client.post(f'/api/admin/payments/webhooks/{handled_err.id}/acknowledge/', {'reason': 'nope'}).status_code == 403

    # Unprocessed webhook cannot be dismissed as reviewed
    assert fin_client.post(f'/api/admin/payments/webhooks/{unproc.id}/acknowledge/', {'reason': 'try'}).status_code == 409

    # Missing reason rejected
    assert fin_client.post(f'/api/admin/payments/webhooks/{handled_err.id}/acknowledge/', {'reason': '   '}).status_code == 400

    # Mark handled error reviewed
    ack_resp = fin_client.post(
        f'/api/admin/payments/webhooks/{handled_err.id}/acknowledge/',
        {'reason': 'Confirmed mismatch tracked in FinancialEvent'},
        format='json',
    )
    assert ack_resp.status_code == 200
    assert ack_resp.json()['reviewed_at'] is not None
    assert ack_resp.json()['processing_error'] == 'Amount mismatch rejected safely.'

    # Duplicate acknowledge returns 409
    assert fin_client.post(
        f'/api/admin/payments/webhooks/{handled_err.id}/acknowledge/', {'reason': 'again'}, format='json'
    ).status_code == 409

    # Original record & error preserved, audit logged
    handled_err.refresh_from_db()
    assert handled_err.processing_error == 'Amount mismatch rejected safely.'
    assert AuditLog.objects.filter(action='WEBHOOK_ERROR_ACKNOWLEDGED', target_id=str(handled_err.id)).exists()

    # Unresolved FinancialEvent alert stays ACTIVE; unprocessed webhook stays active (count=1)
    telemetry = build_payment_ops_telemetry()
    assert telemetry['failed_webhooks']['unprocessed_count'] == 1
    assert telemetry['failed_webhooks']['handled_unreviewed_count'] == 0
    assert telemetry['failed_webhooks']['reviewed_count'] == 1
    alert_codes = {a['code'] for a in telemetry['alerts']}
    assert 'UNRESOLVED_FINANCIAL_EVENTS' in alert_codes
    assert 'WEBHOOK_PROCESSING_FAILED' in alert_codes

    # Pagination & state filter checks
    active_page = fin_client.get('/api/admin/payments/webhooks/failed/?state=active&page=1&page_size=1')
    assert active_page.status_code == 200
    assert active_page.json()['count'] == 1
    assert active_page.json()['results'][0]['event_id'] == 'evt_UNPROC_1'

    reviewed_page = fin_client.get('/api/admin/payments/webhooks/failed/?state=reviewed&page=1&page_size=1')
    assert reviewed_page.status_code == 200
    assert reviewed_page.json()['count'] == 1
    assert reviewed_page.json()['results'][0]['event_id'] == 'evt_HANDLED_ERR_1'


@pytest.mark.django_db
def test_authorized_payment_wording_rbac_pagination_and_redaction_hygiene(hardening_bundle):
    old_auth = Payment.objects.create(
        booking=hardening_bundle['booking'],
        razorpay_order_id='order_AUTH_CONSERVATIVE',
        razorpay_payment_id='pay_AUTH_CONSERVATIVE',
        amount_paise=50000,
        currency='INR',
        status=Payment.Status.AUTHORIZED,
        reservation_generation=1,
    )
    Payment.objects.filter(pk=old_auth.pk).update(created_at=timezone.now() - timedelta(hours=15))

    telemetry = build_payment_ops_telemetry()
    auth_alert = next(a for a in telemetry['alerts'] if a['code'] == 'AUTHORIZED_PAYMENT_OVERDUE')
    assert '72h' not in auth_alert['title'].lower()
    assert '72h' not in auth_alert['detail'].lower()
    assert 'razorpay dashboard' in auth_alert['detail'].lower()

    fin_client = APIClient()
    fin_client.force_authenticate(user=hardening_bundle['finance_admin'])
    auth_resp = fin_client.get('/api/admin/payments/authorized/')
    assert auth_resp.status_code == 200
    row = auth_resp.json()['results'][0]
    assert row['needs_capture_review'] is True
    assert row['over_12h'] is True
    assert 'hours_until_72h_refund' in row  # backward compatibility preserved

    # Bare is_staff=True participant MUST NOT access IsSuperOrTechAdmin endpoints
    bare_client = APIClient()
    bare_client.force_authenticate(user=hardening_bundle['bare_staff'])
    assert bare_client.get('/api/admin/users/').status_code == 403

    # Paginated admin/users endpoint + reconciliation runs pagination
    super_client = APIClient()
    super_client.force_authenticate(user=hardening_bundle['super_admin'])
    paged_users = super_client.get('/api/admin/users/?page=1&page_size=2')
    assert paged_users.status_code == 200
    assert paged_users.json()['page'] == 1
    assert paged_users.json()['page_size'] == 2
    assert len(paged_users.json()['results']) == 2
    assert paged_users.json()['count'] >= 5

    ReconciliationRun.objects.create(trigger=ReconciliationRun.Trigger.SCHEDULED, status=ReconciliationRun.Status.SUCCEEDED)
    ReconciliationRun.objects.create(trigger=ReconciliationRun.Trigger.ADMIN, status=ReconciliationRun.Status.SUCCEEDED)
    runs_page = fin_client.get('/api/admin/payments/reconciliation-runs/?page=1&page_size=1')
    assert runs_page.status_code == 200
    assert runs_page.json()['count'] >= 2
    assert len(runs_page.json()['results']) == 1

    # Redaction constant matches actual emitted audit action name
    assert 'STALE_GENERATION_PAYMENT_CAPTURED_MANUAL_REVIEW' in FINANCE_REDACTED_AUDIT_ACTIONS
