import hashlib
import hmac
import json
from datetime import timedelta
from unittest.mock import patch

import pytest
from django.core.cache import caches
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.bookings.models import Booking
from apps.events.models import Event
from apps.notifications.models import EmailOutbox
from apps.payments.models import FinancialEvent, Payment, PaymentOrderAttempt
from apps.tickets.models import Ticket


def _sign_webhook(raw_body: bytes, secret: str) -> str:
    return hmac.new(secret.encode('utf-8'), raw_body, hashlib.sha256).hexdigest()


@pytest.fixture
def cap_one_event(db):
    return Event.objects.create(
        slug='phase-b-single-seat',
        official_name='PHASE B SINGLE SEAT',
        short_name='Phase B',
        category='Workshop',
        registration_mode=Event.RegistrationMode.INDIVIDUAL,
        fee_paise=20000,
        capacity=1,
        capacity_unit=Event.CapacityUnit.BOOKINGS,
        is_published=True,
        is_registration_open=True,
    )


def _create_booking(user: User, event_slug: str, phone: str = '9876543210') -> tuple[APIClient, dict]:
    cli = APIClient()
    cli.force_authenticate(user=user)
    res = cli.post(
        '/api/bookings/',
        {
            'event_slug': event_slug,
            'members': [
                {
                    'full_name': user.full_name or 'Participant',
                    'email': user.email,
                    'phone': phone,
                    'college': 'REC',
                    'year_of_study': 'III Year',
                    'is_leader': True,
                }
            ],
        },
        format='json',
    )
    assert res.status_code == 201, res.content
    return cli, res.json()


@pytest.mark.django_db(transaction=True)
def test_sync_payment_recovers_webhook_confirmed_booking_after_browser_closure(settings, cap_one_event):
    """Test 1 & 6 & 7: Webhook confirmed booking -> repeated sync-payment is idempotent with 1 QR ticket and 0 new orders."""
    settings.RAZORPAY_KEY_ID = 'rzp_test_sync_wh'
    settings.RAZORPAY_KEY_SECRET = 'sync_wh_secret'
    settings.RAZORPAY_WEBHOOK_SECRET = 'whsec_sync_wh_123'

    user = User.objects.create_user(email='pb_wh@rec.edu', password='StrongPassword2027!', is_verified=True)
    cli, booking = _create_booking(user, cap_one_event.slug)

    with patch(
        'apps.payments.services.create_razorpay_order',
        return_value={'id': 'order_PB_WH_1', 'amount': 20000, 'currency': 'INR'},
    ):
        assert cli.post('/api/payments/orders/', {'booking_id': booking['id']}, format='json').status_code == 200

    # Browser closed; booking serializer reflects unresolved payment while pending
    mine_before = cli.get('/api/bookings/mine/').json()
    assert mine_before[0]['has_unresolved_payment'] is True
    assert mine_before[0]['can_resume'] is False

    # Webhook confirms asynchronously
    wh_body = json.dumps(
        {
            'event': 'payment.captured',
            'payload': {
                'payment': {
                    'entity': {
                        'id': 'pay_PB_WH_1',
                        'order_id': 'order_PB_WH_1',
                        'amount': 20000,
                        'currency': 'INR',
                    }
                }
            },
        }
    ).encode('utf-8')
    assert (
        APIClient()
        .post(
            '/api/webhooks/razorpay/',
            data=wh_body,
            content_type='application/json',
            HTTP_X_RAZORPAY_SIGNATURE=_sign_webhook(wh_body, settings.RAZORPAY_WEBHOOK_SECRET),
            HTTP_X_RAZORPAY_EVENT_ID='evt_pb_wh_1',
        )
        .status_code
        == 200
    )

    with patch(
        'apps.payments.services.create_razorpay_order',
        side_effect=AssertionError('sync-payment must never create a new Razorpay order!'),
    ):
        s1 = cli.post(f"/api/bookings/{booking['id']}/sync-payment/", {}, format='json')
        s2 = cli.post(f"/api/bookings/{booking['id']}/sync-payment/", {}, format='json')

    assert s1.status_code == 200
    assert s2.status_code == 200
    assert s1.json()['sync_outcome'] == Booking.Status.CONFIRMED
    assert s1.json()['gateway_payment_state'] == 'captured'
    assert s1.json()['booking']['status'] == Booking.Status.CONFIRMED
    assert s1.json()['booking']['ticket']['qr_payload'].startswith('FF27.')
    assert Ticket.objects.filter(booking_id=booking['id']).count() == 1


@pytest.mark.django_db(transaction=True)
def test_sync_payment_discovers_captured_and_authorized_and_timeout_uncertain(settings, cap_one_event):
    """Tests 2, 3, 4, 6, 7, 10: Discover captured, authorized, and timeout uncertain states truthfully."""
    settings.RAZORPAY_KEY_ID = 'rzp_test_sync_states'
    settings.RAZORPAY_KEY_SECRET = 'sync_states_secret'

    # Case A: Timeout while order open -> returns PAYMENT_UNCERTAIN, keeps capacity locked, never fails booking
    u1 = User.objects.create_user(email='pb_tmo@rec.edu', password='StrongPassword2027!', is_verified=True)
    cli1, b1 = _create_booking(u1, cap_one_event.slug)
    with patch(
        'apps.payments.services.create_razorpay_order',
        return_value={'id': 'order_PB_TMO_1', 'amount': 20000, 'currency': 'INR'},
    ):
        assert cli1.post('/api/payments/orders/', {'booking_id': b1['id']}, format='json').status_code == 200

    with patch(
        'apps.payments.services.fetch_order_payments',
        side_effect=TimeoutError('Razorpay read timeout'),
    ), patch(
        'apps.payments.services.create_razorpay_order',
        side_effect=AssertionError('Must not create order during sync-payment'),
    ):
        tmo_res = cli1.post(f"/api/bookings/{b1['id']}/sync-payment/", {}, format='json')

    assert tmo_res.status_code == 200
    tmo_data = tmo_res.json()
    assert tmo_data['sync_outcome'] == Booking.Status.PAYMENT_UNCERTAIN
    assert tmo_data['gateway_reachable'] is False
    assert tmo_data['booking']['has_unresolved_payment'] is True
    assert 'do not pay again' in tmo_data['message'].lower()

    # Second leader CANNOT steal capacity while u1's hold is uncertain
    u2 = User.objects.create_user(email='pb_rival@rec.edu', password='StrongPassword2027!', is_verified=True)
    cli2 = APIClient()
    cli2.force_authenticate(user=u2)
    rival_res = cli2.post(
        '/api/bookings/',
        {
            'event_slug': cap_one_event.slug,
            'members': [
                {
                    'full_name': 'Rival User',
                    'email': u2.email,
                    'phone': '9876543299',
                    'college': 'REC',
                    'year_of_study': 'II Year',
                    'is_leader': True,
                }
            ],
        },
        format='json',
    )
    assert rival_res.status_code == 409

    # Case B: Next sync finds AUTHORIZED payment (e.g. UPI late auth pending capture)
    Booking.objects.filter(pk=b1['id']).update(reservation_expires_at=timezone.now() - timedelta(seconds=10))
    with patch(
        'apps.payments.services.fetch_order_payments',
        return_value=[{'id': 'pay_PB_AUTH_1', 'status': 'authorized', 'amount': 20000, 'currency': 'INR'}],
    ):
        auth_res = cli1.post(f"/api/bookings/{b1['id']}/sync-payment/", {}, format='json')

    assert auth_res.status_code == 200
    auth_data = auth_res.json()
    assert auth_data['sync_outcome'] == Booking.Status.PAYMENT_UNCERTAIN
    assert auth_data['gateway_payment_state'] == 'authorized'
    assert auth_data['booking']['status'] == Booking.Status.PAYMENT_UNCERTAIN
    assert auth_data['booking']['has_authorized_payment'] is True
    assert auth_data['booking']['can_resume'] is False
    assert Ticket.objects.filter(booking_id=b1['id']).count() == 0

    # Case C: Settlement finishes -> sync discovers CAPTURED payment, issues 1 ticket & queues 1 email
    with patch(
        'apps.payments.services.fetch_order_payments',
        return_value=[
            {'id': 'pay_PB_AUTH_1', 'status': 'captured', 'amount': 20000, 'currency': 'INR', 'method': 'upi'}
        ],
    ):
        cap_res = cli1.post(f"/api/bookings/{b1['id']}/sync-payment/", {}, format='json')
        cap_res_repeat = cli1.post(f"/api/bookings/{b1['id']}/sync-payment/", {}, format='json')

    assert cap_res.status_code == 200
    assert cap_res.json()['sync_outcome'] == Booking.Status.CONFIRMED
    assert cap_res.json()['gateway_payment_state'] == 'captured'
    assert cap_res.json()['booking']['ticket']['ticket_code'].startswith('FF27-TKT-')
    assert cap_res_repeat.status_code == 200
    assert Ticket.objects.filter(booking_id=b1['id']).count() == 1
    assert EmailOutbox.objects.filter(booking_id=b1['id'], template_key='BOOKING_CONFIRMED').count() == 1


@pytest.mark.django_db(transaction=True)
def test_sync_payment_non_owner_blocked_and_stale_generation_cannot_confirm(settings, cap_one_event):
    """Tests 5, 8, 10: Non-owner receives 403; stale gen-1 order cannot confirm gen-2 resumed booking."""
    settings.RAZORPAY_KEY_ID = 'rzp_test_sync_gen'
    settings.RAZORPAY_KEY_SECRET = 'sync_gen_secret'

    owner = User.objects.create_user(email='pb_owner@rec.edu', password='StrongPassword2027!', is_verified=True)
    other = User.objects.create_user(email='pb_other@rec.edu', password='StrongPassword2027!', is_verified=True)

    owner_cli, booking = _create_booking(owner, cap_one_event.slug)
    other_cli = APIClient()
    other_cli.force_authenticate(user=other)

    # Test 5: Non-owner blocked cleanly
    assert other_cli.post(f"/api/bookings/{booking['id']}/sync-payment/", {}, format='json').status_code == 403
    assert APIClient().post(f"/api/bookings/{booking['id']}/sync-payment/", {}, format='json').status_code in {401, 403}

    # Simulate gen=1 order resolved as failed -> hold expires -> user resumes to gen=2
    old_order = Payment.objects.create(
        booking_id=booking['id'],
        razorpay_order_id='order_GEN1_STALE',
        amount_paise=20000,
        currency='INR',
        status=Payment.Status.FAILED,
        reservation_generation=1,
    )
    Booking.objects.filter(pk=booking['id']).update(status=Booking.Status.EXPIRED, reservation_expires_at=timezone.now() - timedelta(minutes=1))

    # Ineligible EXPIRED booking returns 409 Conflict with truthful message
    exp_sync = owner_cli.post(f"/api/bookings/{booking['id']}/sync-payment/", {}, format='json')
    assert exp_sync.status_code == 409
    assert exp_sync.json()['sync_outcome'] == Booking.Status.EXPIRED

    resumed = owner_cli.post(f"/api/bookings/{booking['id']}/resume/", {}, format='json')
    assert resumed.status_code == 200
    b_obj = Booking.objects.get(pk=booking['id'])
    assert b_obj.reservation_generation == 2

    # Force old gen=1 order back to CREATED to test late stale-generation payment during gen=2 sync!
    Payment.objects.filter(pk=old_order.pk).update(status=Payment.Status.CREATED)
    with patch(
        'apps.payments.services.fetch_order_payments',
        return_value=[{'id': 'pay_STALE_GEN1', 'status': 'captured', 'amount': 20000, 'currency': 'INR'}],
    ):
        stale_sync = owner_cli.post(f"/api/bookings/{booking['id']}/sync-payment/", {}, format='json')

    assert stale_sync.status_code == 200
    assert stale_sync.json()['sync_outcome'] == Booking.Status.MANUAL_REVIEW_REQUIRED
    assert stale_sync.json()['booking']['status'] == Booking.Status.MANUAL_REVIEW_REQUIRED
    assert Ticket.objects.filter(booking_id=booking['id']).count() == 0
    assert AuditLog.objects.filter(action='STALE_GENERATION_PAYMENT_CAPTURED_MANUAL_REVIEW').exists()


@pytest.mark.django_db
def test_sync_payment_rate_limit_enforced_and_webhook_mismatch_defect_fixes(settings, cap_one_event):
    """Test 9 + Phase A verification fixes: rate limiting returns 429; amount mismatch records UNRESOLVED FinancialEvent & malformed payment object never 500s."""
    settings.RAZORPAY_WEBHOOK_SECRET = 'whsec_phaseb_fixes_123'
    caches['default'].clear()

    user = User.objects.create_user(email='pb_rate@rec.edu', password='StrongPassword2027!', is_verified=True)
    cli, booking = _create_booking(user, cap_one_event.slug)

    # Burst past 12/min payment_sync rate limit -> 429 enforced
    codes = []
    with patch('apps.payments.services.reconcile_single_booking_outside_lock', return_value={'confirmed': 0, 'manual_review': 0, 'uncertain': 0, 'expired': 0, 'recovered_orders': 0, 'errors': 0}):
        for _ in range(15):
            r = cli.post(f"/api/bookings/{booking['id']}/sync-payment/", {}, format='json')
            codes.append(r.status_code)
    assert 200 in codes
    assert 429 in codes
    caches['default'].clear()

    # Phase A defect fix 1: amount_mismatch webhook creates UNRESOLVED FinancialEvent + rejects cleanly
    Payment.objects.create(
        booking_id=booking['id'],
        razorpay_order_id='order_AMT_FIX_1',
        amount_paise=20000,
        currency='INR',
        status=Payment.Status.CREATED,
    )
    bad_amt_body = json.dumps(
        {
            'event': 'payment.captured',
            'payload': {
                'payment': {
                    'entity': {'id': 'pay_AMT_FIX_1', 'order_id': 'order_AMT_FIX_1', 'amount': 100, 'currency': 'INR'}
                }
            },
        }
    ).encode('utf-8')
    amt_res = APIClient().post(
        '/api/webhooks/razorpay/',
        data=bad_amt_body,
        content_type='application/json',
        HTTP_X_RAZORPAY_SIGNATURE=_sign_webhook(bad_amt_body, settings.RAZORPAY_WEBHOOK_SECRET),
        HTTP_X_RAZORPAY_EVENT_ID='evt_amt_fix_1',
    )
    assert amt_res.status_code == 200
    assert amt_res.json()['status'] == 'rejected_mismatch'
    assert FinancialEvent.objects.filter(
        external_event_id='evt_amt_fix_1',
        resolution_status=FinancialEvent.ResolutionStatus.UNRESOLVED,
    ).exists()

    # Phase A defect fix 2: non-dict payload entities ('payment': []) do not crash with AttributeError
    weird_body = json.dumps({'event': 'refund.created', 'payload': {'payment': [], 'refund': None}}).encode('utf-8')
    weird_res = APIClient().post(
        '/api/webhooks/razorpay/',
        data=weird_body,
        content_type='application/json',
        HTTP_X_RAZORPAY_SIGNATURE=_sign_webhook(weird_body, settings.RAZORPAY_WEBHOOK_SECRET),
        HTTP_X_RAZORPAY_EVENT_ID='evt_weird_list_1',
    )
    assert weird_res.status_code == 200
    assert FinancialEvent.objects.filter(
        external_event_id='evt_weird_list_1',
        resolution_status=FinancialEvent.ResolutionStatus.UNRESOLVED,
    ).exists()
