import hashlib
import hmac
import json
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from unittest.mock import patch

import pytest
from django.db import connections
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.bookings.models import Booking
from apps.events.models import Event
from apps.payments.models import Payment, WebhookEvent
from apps.payments.services import reconcile_pending_payments
from apps.tickets.models import Ticket


def _sign_checkout(order_id: str, payment_id: str, secret: str) -> str:
    msg = f'{order_id}|{payment_id}'.encode('utf-8')
    return hmac.new(secret.encode('utf-8'), msg, hashlib.sha256).hexdigest()


def _sign_webhook(raw_body: bytes, secret: str) -> str:
    return hmac.new(secret.encode('utf-8'), raw_body, hashlib.sha256).hexdigest()


@pytest.fixture
def verified_leader(db):
    return User.objects.create_user(
        email='leader@rec.edu',
        password='StrongPassword2027!',
        full_name='Aarav Leader',
        phone='9876543210',
        is_verified=True,
    )


@pytest.fixture
def second_leader(db):
    return User.objects.create_user(
        email='second@rec.edu',
        password='StrongPassword2027!',
        full_name='Meera Second',
        phone='9876543211',
        is_verified=True,
    )


@pytest.fixture
def paid_event(db):
    return Event.objects.create(
        slug='cine-auction-phase3',
        official_name='CINE AUCTION',
        short_name='Cine Auction',
        category='Pitching & Strategy',
        registration_mode=Event.RegistrationMode.TEAM,
        fee_paise=25000,
        capacity=1,
        min_team_size=1,
        max_team_size=4,
        is_published=True,
        is_registration_open=True,
    )


def _create_booking(client: APIClient, event_slug: str, email: str, phone: str) -> dict:
    resp = client.post(
        '/api/bookings/',
        {
            'event_slug': event_slug,
            'team_name': f'Team {email}',
            'members': [
                {
                    'full_name': 'Participant One',
                    'email': email,
                    'phone': phone,
                    'college': 'REC',
                    'year_of_study': 'III Year',
                    'is_leader': True,
                }
            ],
        },
        format='json',
    )
    assert resp.status_code == 201, resp.content
    return resp.json()


@pytest.mark.django_db
def test_order_creation_authoritative_amount_reuse_and_signature_verify(
    settings, verified_leader, second_leader, paid_event
):
    settings.RAZORPAY_KEY_ID = 'rzp_test_local_unit'
    settings.RAZORPAY_KEY_SECRET = 'test_secret_123456'

    client = APIClient()
    client.force_authenticate(user=verified_leader)
    booking_data = _create_booking(client, paid_event.slug, verified_leader.email, '9876543210')

    with patch('apps.payments.services.create_razorpay_order') as mock_create:
        mock_create.return_value = {
            'id': 'order_RZP_001',
            'amount': 25000,
            'currency': 'INR',
            'status': 'created',
        }
        order_resp_1 = client.post(
            '/api/payments/orders/',
            {'booking_id': booking_data['id']},
            format='json',
        )
        assert order_resp_1.status_code == 200
        assert order_resp_1.json()['amount_paise'] == 25000
        assert order_resp_1.json()['razorpay_order_id'] == 'order_RZP_001'
        assert 'test_secret_123456' not in json.dumps(order_resp_1.json())

        # Second rapid click reuses recent open order rather than creating duplicates
        order_resp_2 = client.post(
            '/api/payments/orders/',
            {'booking_id': booking_data['id']},
            format='json',
        )
        assert order_resp_2.status_code == 200
        assert order_resp_2.json()['razorpay_order_id'] == 'order_RZP_001'
        assert mock_create.call_count == 1

    # Another user cannot verify or hijack this payment order
    other_client = APIClient()
    other_client.force_authenticate(user=second_leader)
    valid_sig = _sign_checkout('order_RZP_001', 'pay_RZP_001', settings.RAZORPAY_KEY_SECRET)
    hijack = other_client.post(
        '/api/payments/verify/',
        {
            'razorpay_order_id': 'order_RZP_001',
            'razorpay_payment_id': 'pay_RZP_001',
            'razorpay_signature': valid_sig,
        },
        format='json',
    )
    assert hijack.status_code == 403

    # Forged signature must fail cleanly and leave booking PENDING_PAYMENT
    forged = client.post(
        '/api/payments/verify/',
        {
            'razorpay_order_id': 'order_RZP_001',
            'razorpay_payment_id': 'pay_RZP_001',
            'razorpay_signature': '0' * 64,
        },
        format='json',
    )
    assert forged.status_code == 400
    assert Booking.objects.get(pk=booking_data['id']).status == Booking.Status.PENDING_PAYMENT

    # Valid signature confirms booking atomically and logs audit entry
    verify_ok = client.post(
        '/api/payments/verify/',
        {
            'razorpay_order_id': 'order_RZP_001',
            'razorpay_payment_id': 'pay_RZP_001',
            'razorpay_signature': valid_sig,
        },
        format='json',
    )
    assert verify_ok.status_code == 200
    assert verify_ok.json()['booking']['status'] == Booking.Status.CONFIRMED
    payment = Payment.objects.get(razorpay_order_id='order_RZP_001')
    assert payment.status == Payment.Status.CAPTURED
    assert payment.razorpay_payment_id == 'pay_RZP_001'
    assert AuditLog.objects.filter(action='BOOKING_CONFIRMED', target_id=booking_data['id']).exists()


@pytest.mark.django_db
def test_webhook_signature_idempotency_and_amount_mismatch_protection(
    settings, verified_leader, paid_event
):
    settings.RAZORPAY_KEY_ID = 'rzp_test_local_unit'
    settings.RAZORPAY_KEY_SECRET = 'test_secret_123456'
    settings.RAZORPAY_WEBHOOK_SECRET = 'webhook_secret_xyz'

    client = APIClient()
    client.force_authenticate(user=verified_leader)
    booking_data = _create_booking(client, paid_event.slug, verified_leader.email, '9876543210')

    with patch('apps.payments.services.create_razorpay_order') as mock_create:
        mock_create.return_value = {'id': 'order_WH_001', 'amount': 25000, 'currency': 'INR'}
        client.post('/api/payments/orders/', {'booking_id': booking_data['id']}, format='json')

    anon = APIClient()

    # Mismatched amount webhook must be rejected and NOT confirm booking
    bad_amt_body = json.dumps({
        'event': 'payment.captured',
        'payload': {
            'payment': {
                'entity': {
                    'id': 'pay_WH_BAD',
                    'order_id': 'order_WH_001',
                    'amount': 100,
                    'currency': 'INR',
                }
            }
        },
    }).encode('utf-8')
    bad_amt_resp = anon.post(
        '/api/webhooks/razorpay/',
        data=bad_amt_body,
        content_type='application/json',
        HTTP_X_RAZORPAY_SIGNATURE=_sign_webhook(bad_amt_body, settings.RAZORPAY_WEBHOOK_SECRET),
        HTTP_X_RAZORPAY_EVENT_ID='evt_bad_amt',
    )
    assert bad_amt_resp.status_code == 200
    assert bad_amt_resp.json()['status'] == 'rejected_mismatch'
    assert Booking.objects.get(pk=booking_data['id']).status == Booking.Status.PENDING_PAYMENT

    # Invalid signature must return 400
    good_body = json.dumps({
        'event': 'payment.captured',
        'payload': {
            'payment': {
                'entity': {
                    'id': 'pay_WH_GOOD',
                    'order_id': 'order_WH_001',
                    'amount': 25000,
                    'currency': 'INR',
                    'method': 'upi',
                }
            }
        },
    }).encode('utf-8')
    bad_sig_resp = anon.post(
        '/api/webhooks/razorpay/',
        data=good_body,
        content_type='application/json',
        HTTP_X_RAZORPAY_SIGNATURE='invalid-signature',
        HTTP_X_RAZORPAY_EVENT_ID='evt_good_1',
    )
    assert bad_sig_resp.status_code == 400

    # Valid webhook confirms once; replay is idempotent duplicate
    sig = _sign_webhook(good_body, settings.RAZORPAY_WEBHOOK_SECRET)
    ok_resp = anon.post(
        '/api/webhooks/razorpay/',
        data=good_body,
        content_type='application/json',
        HTTP_X_RAZORPAY_SIGNATURE=sig,
        HTTP_X_RAZORPAY_EVENT_ID='evt_good_1',
    )
    assert ok_resp.status_code == 200
    assert ok_resp.json()['status'] == 'processed'
    assert Booking.objects.get(pk=booking_data['id']).status == Booking.Status.CONFIRMED

    replay_resp = anon.post(
        '/api/webhooks/razorpay/',
        data=good_body,
        content_type='application/json',
        HTTP_X_RAZORPAY_SIGNATURE=sig,
        HTTP_X_RAZORPAY_EVENT_ID='evt_good_1',
    )
    assert replay_resp.status_code == 200
    assert replay_resp.json()['status'] == 'duplicate'
    assert WebhookEvent.objects.filter(event_id='evt_good_1').count() == 1
    assert AuditLog.objects.filter(action='BOOKING_CONFIRMED', target_id=booking_data['id']).count() == 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_confirmation_never_oversells_capacity(
    settings, verified_leader, second_leader, paid_event
):
    settings.RAZORPAY_KEY_ID = 'rzp_test_local_unit'
    settings.RAZORPAY_KEY_SECRET = 'test_secret_123456'

    c1 = APIClient()
    c1.force_authenticate(user=verified_leader)
    b1 = _create_booking(c1, paid_event.slug, verified_leader.email, '9876543210')

    with patch('apps.payments.services.create_razorpay_order') as mock_create:
        mock_create.return_value = {'id': 'order_RACE_1', 'amount': 25000, 'currency': 'INR'}
        c1.post('/api/payments/orders/', {'booking_id': b1['id']}, format='json')

    # Simulate b1 reservation expiring so user2 legitimately books the last seat
    Booking.objects.filter(pk=b1['id']).update(
        reservation_expires_at=timezone.now() - timedelta(minutes=2)
    )

    c2 = APIClient()
    c2.force_authenticate(user=second_leader)
    b2 = _create_booking(c2, paid_event.slug, second_leader.email, '9876543211')
    with patch('apps.payments.services.create_razorpay_order') as mock_create:
        mock_create.return_value = {'id': 'order_RACE_2', 'amount': 25000, 'currency': 'INR'}
        c2.post('/api/payments/orders/', {'booking_id': b2['id']}, format='json')

    # Simulate both verifying concurrently against PostgreSQL row locks (Event -> Booking -> Payment)
    sig1 = _sign_checkout('order_RACE_1', 'pay_RACE_1', settings.RAZORPAY_KEY_SECRET)
    sig2 = _sign_checkout('order_RACE_2', 'pay_RACE_2', settings.RAZORPAY_KEY_SECRET)

    def _run_verify(user, order_id, payment_id, sig):
        connections.close_all()
        try:
            cli = APIClient()
            cli.force_authenticate(user=user)
            res = cli.post(
                '/api/payments/verify/',
                {
                    'razorpay_order_id': order_id,
                    'razorpay_payment_id': payment_id,
                    'razorpay_signature': sig,
                },
                format='json',
            )
            return res.status_code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_run_verify, verified_leader, 'order_RACE_1', 'pay_RACE_1', sig1)
        f2 = pool.submit(_run_verify, second_leader, 'order_RACE_2', 'pay_RACE_2', sig2)
        statuses = sorted([f1.result(), f2.result()])

    # Exactly one winner (200 CONFIRMED) and one capacity conflict (409 REFUND_PENDING)
    assert statuses == [200, 409]
    assert Booking.objects.filter(event=paid_event, status=Booking.Status.CONFIRMED).count() == 1
    assert Booking.objects.filter(event=paid_event, status=Booking.Status.REFUND_PENDING).count() == 1


@pytest.mark.django_db
def test_reconciliation_and_free_event_confirmation(
    settings, verified_leader, second_leader, paid_event
):
    settings.RAZORPAY_KEY_ID = 'rzp_test_local_unit'
    settings.RAZORPAY_KEY_SECRET = 'test_secret_123456'

    c1 = APIClient()
    c1.force_authenticate(user=verified_leader)
    b1 = _create_booking(c1, paid_event.slug, verified_leader.email, '9876543210')

    # Paid bookings cannot bypass Razorpay via free-confirm
    bypass_resp = c1.post('/api/payments/free-confirm/', {'booking_id': b1['id']}, format='json')
    assert bypass_resp.status_code == 400

    with patch('apps.payments.services.create_razorpay_order') as mock_create:
        mock_create.return_value = {'id': 'order_REC_1', 'amount': 25000, 'currency': 'INR'}
        c1.post('/api/payments/orders/', {'booking_id': b1['id']}, format='json')

    # Reconciler discovers gateway captured payment missed by browser callback
    with patch('apps.payments.services.fetch_order_payments') as mock_fetch:
        mock_fetch.return_value = [
            {
                'id': 'pay_REC_1',
                'status': 'captured',
                'amount': 25000,
                'currency': 'INR',
                'method': 'card',
            }
        ]
        stats = reconcile_pending_payments(older_than_minutes=0)
    assert stats['confirmed'] == 1
    assert Booking.objects.get(pk=b1['id']).status == Booking.Status.CONFIRMED

    # Free event confirms cleanly through free-confirm endpoint
    free_event = Event.objects.create(
        slug='maaruvedam-free-test',
        official_name='MAARUVEDAM',
        short_name='Maaruvedam',
        category='Stage Mono-Acting',
        registration_mode=Event.RegistrationMode.INDIVIDUAL,
        fee_paise=0,
        capacity=10,
        is_published=True,
        is_registration_open=True,
    )
    c2 = APIClient()
    c2.force_authenticate(user=second_leader)
    free_b = _create_booking(c2, free_event.slug, second_leader.email, '9876543211')
    ok_free = c2.post('/api/payments/free-confirm/', {'booking_id': free_b['id']}, format='json')
    assert ok_free.status_code == 200
    assert ok_free.json()['booking']['status'] == Booking.Status.CONFIRMED


@pytest.mark.django_db
def test_tampered_amount_ignored_and_booking_fee_snapshot_immutable(
    settings, verified_leader, second_leader
):
    settings.RAZORPAY_KEY_ID = 'rzp_test_local_unit'
    settings.RAZORPAY_KEY_SECRET = 'test_secret_123456'

    event = Event.objects.create(
        slug='immutable-fee-test',
        official_name='IMMUTABLE FEE EVENT',
        short_name='Immutable Fee',
        code='IFE',
        category='Test',
        registration_mode=Event.RegistrationMode.TEAM,
        fee_paise=25000,
        capacity=5,
        min_team_size=1,
        max_team_size=3,
        is_published=True,
        is_registration_open=True,
    )

    c1 = APIClient()
    c1.force_authenticate(user=verified_leader)

    # Inject tampered fee fields in POST /api/bookings/
    tampered_booking_resp = c1.post(
        '/api/bookings/',
        {
            'event_slug': event.slug,
            'team_name': 'Tamper Crew',
            'amount_paise': 100,
            'fee_paise': 0,
            'amount': 1,
            'members': [
                {
                    'full_name': 'Aarav Leader',
                    'email': verified_leader.email,
                    'phone': '9876543210',
                    'college': 'REC',
                    'year_of_study': 'III Year',
                    'is_leader': True,
                }
            ],
        },
        format='json',
    )
    assert tampered_booking_resp.status_code == 201
    booking_id = tampered_booking_resp.json()['id']
    assert tampered_booking_resp.json()['amount_paise'] == 25000
    assert Booking.objects.get(pk=booking_id).amount_paise == 25000

    # Updating event.fee_paise affects only new bookings, not existing PENDING_PAYMENT snapshot
    event.fee_paise = 40000
    event.save(update_fields=['fee_paise'])

    c2 = APIClient()
    c2.force_authenticate(user=second_leader)
    new_booking = _create_booking(c2, event.slug, second_leader.email, '9876543211')
    assert new_booking['amount_paise'] == 40000
    assert Booking.objects.get(pk=booking_id).amount_paise == 25000

    # Inject tampered amount fields in POST /api/payments/orders/
    with patch('apps.payments.services.create_razorpay_order') as mock_create:
        mock_create.return_value = {'id': 'order_AUTH_25000', 'amount': 25000, 'currency': 'INR'}
        order_resp = c1.post(
            '/api/payments/orders/',
            {
                'booking_id': booking_id,
                'amount_paise': 100,
                'amount': 100,
            },
            format='json',
        )
    assert order_resp.status_code == 200
    assert order_resp.json()['amount_paise'] == 25000
    assert mock_create.call_args.kwargs['amount_paise'] == 25000
    payment = Payment.objects.get(razorpay_order_id='order_AUTH_25000')
    assert payment.booking_id == uuid.UUID(booking_id)
    assert payment.amount_paise == 25000
    assert Ticket.objects.filter(booking_id=booking_id).count() == 0


@pytest.mark.django_db
def test_cross_user_order_creation_mismatched_payment_id_and_no_ticket_on_incomplete_or_failed(
    settings, verified_leader, second_leader, paid_event
):
    settings.RAZORPAY_KEY_ID = 'rzp_test_local_unit'
    settings.RAZORPAY_KEY_SECRET = 'test_secret_123456'
    settings.RAZORPAY_WEBHOOK_SECRET = 'webhook_secret_xyz'

    owner_client = APIClient()
    owner_client.force_authenticate(user=verified_leader)
    booking_data = _create_booking(owner_client, paid_event.slug, verified_leader.email, '9876543210')
    booking_id = booking_data['id']

    # Cross-user attempt to create an order for someone else's booking must return 403
    attacker_client = APIClient()
    attacker_client.force_authenticate(user=second_leader)
    cross_order = attacker_client.post(
        '/api/payments/orders/',
        {'booking_id': booking_id},
        format='json',
    )
    assert cross_order.status_code == 403
    assert Payment.objects.filter(booking_id=booking_id).count() == 0
    assert Ticket.objects.filter(booking_id=booking_id).count() == 0

    # Incomplete order (CREATED only) links Payment.booking_id and creates 0 tickets
    with patch('apps.payments.services.create_razorpay_order') as mock_create:
        mock_create.return_value = {'id': 'order_FAIL_PATH', 'amount': 25000, 'currency': 'INR'}
        order_resp = owner_client.post('/api/payments/orders/', {'booking_id': booking_id}, format='json')
    assert order_resp.status_code == 200
    payment = Payment.objects.get(razorpay_order_id='order_FAIL_PATH')
    assert payment.booking_id == uuid.UUID(booking_id)
    assert payment.status == Payment.Status.CREATED
    assert Booking.objects.get(pk=booking_id).status == Booking.Status.PENDING_PAYMENT
    assert Ticket.objects.filter(booking_id=booking_id).count() == 0

    # Forged signature fails verification and produces 0 tickets
    forged_resp = owner_client.post(
        '/api/payments/verify/',
        {
            'razorpay_order_id': 'order_FAIL_PATH',
            'razorpay_payment_id': 'pay_ANY_01',
            'razorpay_signature': 'f' * 64,
        },
        format='json',
    )
    assert forged_resp.status_code == 400
    payment.refresh_from_db()
    assert payment.status == Payment.Status.CREATED
    assert Booking.objects.get(pk=booking_id).status == Booking.Status.PENDING_PAYMENT
    assert Ticket.objects.filter(booking_id=booking_id).count() == 0

    # Signature valid for another payment_id fails when paired with a mismatched razorpay_payment_id
    sig_for_other_pay = _sign_checkout('order_FAIL_PATH', 'pay_ORIGINAL_99', settings.RAZORPAY_KEY_SECRET)
    mismatch_resp = owner_client.post(
        '/api/payments/verify/',
        {
            'razorpay_order_id': 'order_FAIL_PATH',
            'razorpay_payment_id': 'pay_TAMPERED_00',
            'razorpay_signature': sig_for_other_pay,
        },
        format='json',
    )
    assert mismatch_resp.status_code == 400
    payment.refresh_from_db()
    assert payment.status == Payment.Status.CREATED
    assert Booking.objects.get(pk=booking_id).status == Booking.Status.PENDING_PAYMENT
    assert Ticket.objects.filter(booking_id=booking_id).count() == 0

    # Failed payment state (payment.failed) leaves Booking unconfirmed with 0 tickets
    failed_body = json.dumps({
        'event': 'payment.failed',
        'payload': {
            'payment': {
                'entity': {
                    'id': 'pay_FAILED_1',
                    'order_id': 'order_FAIL_PATH',
                    'error_description': 'Card declined in test simulation',
                }
            }
        },
    }).encode('utf-8')
    anon = APIClient()
    fail_wh = anon.post(
        '/api/webhooks/razorpay/',
        data=failed_body,
        content_type='application/json',
        HTTP_X_RAZORPAY_SIGNATURE=_sign_webhook(failed_body, settings.RAZORPAY_WEBHOOK_SECRET),
        HTTP_X_RAZORPAY_EVENT_ID='evt_failed_path_1',
    )
    assert fail_wh.status_code == 200
    payment.refresh_from_db()
    assert payment.booking_id == uuid.UUID(booking_id)
    assert payment.status == Payment.Status.FAILED
    assert Booking.objects.get(pk=booking_id).status == Booking.Status.PAYMENT_FAILED
    assert Ticket.objects.filter(booking_id=booking_id).count() == 0


@pytest.mark.skipif(
    os.environ.get('RUN_RAZORPAY_TEST_MODE_INTEGRATION') != '1',
    reason='Opt-in only: set RUN_RAZORPAY_TEST_MODE_INTEGRATION=1 to hit Razorpay Test Mode Orders API.',
)
@pytest.mark.django_db
def test_optional_real_razorpay_test_mode_order_creation(settings, verified_leader, paid_event):
    key_id = (settings.RAZORPAY_KEY_ID or '').strip()
    key_secret = (settings.RAZORPAY_KEY_SECRET or '').strip()
    assert key_id.startswith('rzp_test_'), 'Opt-in integration test only allows rzp_test_ keys.'
    assert key_secret and 'placeholder' not in key_secret.lower()

    client = APIClient()
    client.force_authenticate(user=verified_leader)
    booking_data = _create_booking(client, paid_event.slug, verified_leader.email, '9876543210')
    booking_id = booking_data['id']

    resp = client.post('/api/payments/orders/', {'booking_id': booking_id}, format='json')
    assert resp.status_code == 200, resp.content
    body = resp.json()

    assert body['razorpay_order_id'].startswith('order_')
    assert body['amount_paise'] == paid_event.fee_paise
    assert key_secret not in json.dumps(body)

    payment = Payment.objects.get(razorpay_order_id=body['razorpay_order_id'])
    assert payment.booking_id == uuid.UUID(booking_id)
    assert payment.amount_paise == paid_event.fee_paise
    assert payment.status == Payment.Status.CREATED
    assert Booking.objects.get(pk=booking_id).status == Booking.Status.PENDING_PAYMENT
    assert Ticket.objects.filter(booking_id=booking_id).count() == 0


@pytest.mark.django_db
def test_webhook_order_paid_missing_amount_currency_and_booking_mismatch(
    settings, verified_leader, paid_event
):
    settings.RAZORPAY_KEY_ID = 'rzp_test_local_unit'
    settings.RAZORPAY_KEY_SECRET = 'test_secret_123456'
    settings.RAZORPAY_WEBHOOK_SECRET = 'webhook_secret_xyz'

    client = APIClient()
    client.force_authenticate(user=verified_leader)
    booking_data = _create_booking(client, paid_event.slug, verified_leader.email, '9876543210')
    booking_id = booking_data['id']
    booking_ref = booking_data['booking_ref']

    with patch('apps.payments.services.create_razorpay_order') as mock_create:
        mock_create.return_value = {'id': 'order_WH_EDGE_1', 'amount': 25000, 'currency': 'INR'}
        client.post('/api/payments/orders/', {'booking_id': booking_id}, format='json')

    anon = APIClient()

    # 1) Missing amount in payment.captured must be rejected (never silently skipped)
    missing_amt_body = json.dumps({
        'event': 'payment.captured',
        'payload': {'payment': {'entity': {'id': 'pay_NO_AMT', 'order_id': 'order_WH_EDGE_1', 'currency': 'INR'}}},
    }).encode('utf-8')
    r1 = anon.post(
        '/api/webhooks/razorpay/',
        data=missing_amt_body,
        content_type='application/json',
        HTTP_X_RAZORPAY_SIGNATURE=_sign_webhook(missing_amt_body, settings.RAZORPAY_WEBHOOK_SECRET),
        HTTP_X_RAZORPAY_EVENT_ID='evt_missing_amt',
    )
    assert r1.status_code == 200
    assert r1.json()['status'] == 'rejected_mismatch'
    assert 'webhook_secret_xyz' not in json.dumps(r1.json())

    # 2) Mismatched currency (USD vs INR) must be rejected
    bad_curr_body = json.dumps({
        'event': 'payment.captured',
        'payload': {
            'payment': {
                'entity': {'id': 'pay_USD', 'order_id': 'order_WH_EDGE_1', 'amount': 25000, 'currency': 'USD'}
            }
        },
    }).encode('utf-8')
    r2 = anon.post(
        '/api/webhooks/razorpay/',
        data=bad_curr_body,
        content_type='application/json',
        HTTP_X_RAZORPAY_SIGNATURE=_sign_webhook(bad_curr_body, settings.RAZORPAY_WEBHOOK_SECRET),
        HTTP_X_RAZORPAY_EVENT_ID='evt_bad_curr',
    )
    assert r2.status_code == 200
    assert r2.json()['status'] == 'rejected_mismatch'

    # 3) Mismatched booking_ref in notes must be rejected
    bad_note_body = json.dumps({
        'event': 'order.paid',
        'payload': {
            'order': {
                'entity': {
                    'id': 'order_WH_EDGE_1',
                    'amount_paid': 25000,
                    'currency': 'INR',
                    'notes': {'booking_id': booking_id, 'booking_ref': 'FF27-WRONG'},
                }
            }
        },
    }).encode('utf-8')
    r3 = anon.post(
        '/api/webhooks/razorpay/',
        data=bad_note_body,
        content_type='application/json',
        HTTP_X_RAZORPAY_SIGNATURE=_sign_webhook(bad_note_body, settings.RAZORPAY_WEBHOOK_SECRET),
        HTTP_X_RAZORPAY_EVENT_ID='evt_bad_note',
    )
    assert r3.status_code == 200
    assert r3.json()['status'] == 'rejected_mismatch'
    assert Booking.objects.get(pk=booking_id).status == Booking.Status.PENDING_PAYMENT
    assert Ticket.objects.filter(booking_id=booking_id).count() == 0
    assert WebhookEvent.objects.get(event_id='evt_bad_note').processing_error

    # 4) Valid order.paid with matching order_id, amount_paid, currency, and booking notes confirms cleanly
    good_order_paid = json.dumps({
        'event': 'order.paid',
        'payload': {
            'order': {
                'entity': {
                    'id': 'order_WH_EDGE_1',
                    'amount_paid': 25000,
                    'currency': 'INR',
                    'status': 'paid',
                    'notes': {'booking_id': booking_id, 'booking_ref': booking_ref},
                }
            },
            'payment': {
                'entity': {
                    'id': 'pay_EDGE_OK',
                    'order_id': 'order_WH_EDGE_1',
                    'amount': 25000,
                    'currency': 'INR',
                    'method': 'netbanking',
                }
            },
        },
    }).encode('utf-8')
    r4 = anon.post(
        '/api/webhooks/razorpay/',
        data=good_order_paid,
        content_type='application/json',
        HTTP_X_RAZORPAY_SIGNATURE=_sign_webhook(good_order_paid, settings.RAZORPAY_WEBHOOK_SECRET),
        HTTP_X_RAZORPAY_EVENT_ID='evt_order_paid_ok',
    )
    assert r4.status_code == 200
    assert r4.json()['status'] == 'processed'
    assert Booking.objects.get(pk=booking_id).status == Booking.Status.CONFIRMED
    assert Ticket.objects.filter(booking_id=booking_id).count() == 1


@pytest.mark.django_db
def test_webhook_out_of_order_events_never_duplicate_or_downgrade(
    settings, verified_leader, second_leader, paid_event
):
    settings.RAZORPAY_KEY_ID = 'rzp_test_local_unit'
    settings.RAZORPAY_KEY_SECRET = 'test_secret_123456'
    settings.RAZORPAY_WEBHOOK_SECRET = 'webhook_secret_xyz'

    paid_event.capacity = 5
    paid_event.save(update_fields=['capacity'])

    c1 = APIClient()
    c1.force_authenticate(user=verified_leader)
    b1 = _create_booking(c1, paid_event.slug, verified_leader.email, '9876543210')
    b1_id = b1['id']

    with patch('apps.payments.services.create_razorpay_order') as mock_create:
        mock_create.return_value = {'id': 'order_OOO_1', 'amount': 25000, 'currency': 'INR'}
        c1.post('/api/payments/orders/', {'booking_id': b1_id}, format='json')

    anon = APIClient()

    # Scenario A: payment.captured arrives BEFORE checkout verify & BEFORE order.paid,
    # followed later by a delayed stale payment.failed event.
    cap_body = json.dumps({
        'event': 'payment.captured',
        'payload': {
            'payment': {
                'entity': {
                    'id': 'pay_OOO_1',
                    'order_id': 'order_OOO_1',
                    'amount': 25000,
                    'currency': 'INR',
                }
            }
        },
    }).encode('utf-8')
    res_cap = anon.post(
        '/api/webhooks/razorpay/',
        data=cap_body,
        content_type='application/json',
        HTTP_X_RAZORPAY_SIGNATURE=_sign_webhook(cap_body, settings.RAZORPAY_WEBHOOK_SECRET),
        HTTP_X_RAZORPAY_EVENT_ID='evt_ooo_cap_1',
    )
    assert res_cap.status_code == 200
    assert Ticket.objects.filter(booking_id=b1_id).count() == 1

    # Distinct event_id order.paid arrives second: must remain idempotent with 1 ticket and 1 audit log
    op_body = json.dumps({
        'event': 'order.paid',
        'payload': {
            'order': {'entity': {'id': 'order_OOO_1', 'amount_paid': 25000, 'currency': 'INR'}}
        },
    }).encode('utf-8')
    res_op = anon.post(
        '/api/webhooks/razorpay/',
        data=op_body,
        content_type='application/json',
        HTTP_X_RAZORPAY_SIGNATURE=_sign_webhook(op_body, settings.RAZORPAY_WEBHOOK_SECRET),
        HTTP_X_RAZORPAY_EVENT_ID='evt_ooo_op_2',
    )
    assert res_op.status_code == 200
    assert Ticket.objects.filter(booking_id=b1_id).count() == 1
    assert AuditLog.objects.filter(action='BOOKING_CONFIRMED', target_id=b1_id).count() == 1

    # Late/delayed payment.failed arrives AFTER capture: must NOT downgrade CONFIRMED or CAPTURED
    late_fail_body = json.dumps({
        'event': 'payment.failed',
        'payload': {
            'payment': {'entity': {'id': 'pay_OOO_OLD_ATTEMPT', 'order_id': 'order_OOO_1'}}
        },
    }).encode('utf-8')
    res_fail = anon.post(
        '/api/webhooks/razorpay/',
        data=late_fail_body,
        content_type='application/json',
        HTTP_X_RAZORPAY_SIGNATURE=_sign_webhook(late_fail_body, settings.RAZORPAY_WEBHOOK_SECRET),
        HTTP_X_RAZORPAY_EVENT_ID='evt_ooo_late_fail_3',
    )
    assert res_fail.status_code == 200
    assert Booking.objects.get(pk=b1_id).status == Booking.Status.CONFIRMED
    assert Payment.objects.get(razorpay_order_id='order_OOO_1').status == Payment.Status.CAPTURED
    assert Ticket.objects.filter(booking_id=b1_id).count() == 1

    # Subsequent browser checkout verify after webhook already confirmed returns 200 idempotently
    sig_verify = _sign_checkout('order_OOO_1', 'pay_OOO_1', settings.RAZORPAY_KEY_SECRET)
    verify_after = c1.post(
        '/api/payments/verify/',
        {
            'razorpay_order_id': 'order_OOO_1',
            'razorpay_payment_id': 'pay_OOO_1',
            'razorpay_signature': sig_verify,
        },
        format='json',
    )
    assert verify_after.status_code == 200
    assert Ticket.objects.filter(booking_id=b1_id).count() == 1

    # Scenario B: payment.failed arrives FIRST (0 tickets), then delayed capture/order.paid confirms cleanly
    c2 = APIClient()
    c2.force_authenticate(user=second_leader)
    b2 = _create_booking(c2, paid_event.slug, second_leader.email, '9876543211')
    b2_id = b2['id']

    with patch('apps.payments.services.create_razorpay_order') as mock_create:
        mock_create.return_value = {'id': 'order_OOO_2', 'amount': 25000, 'currency': 'INR'}
        c2.post('/api/payments/orders/', {'booking_id': b2_id}, format='json')

    fail_first = json.dumps({
        'event': 'payment.failed',
        'payload': {'payment': {'entity': {'id': 'pay_OOO_2_FAIL', 'order_id': 'order_OOO_2'}}},
    }).encode('utf-8')
    anon.post(
        '/api/webhooks/razorpay/',
        data=fail_first,
        content_type='application/json',
        HTTP_X_RAZORPAY_SIGNATURE=_sign_webhook(fail_first, settings.RAZORPAY_WEBHOOK_SECRET),
        HTTP_X_RAZORPAY_EVENT_ID='evt_ooo_b2_fail',
    )
    assert Booking.objects.get(pk=b2_id).status == Booking.Status.PAYMENT_FAILED
    assert Ticket.objects.filter(booking_id=b2_id).count() == 0

    cap_after = json.dumps({
        'event': 'payment.captured',
        'payload': {
            'payment': {
                'entity': {'id': 'pay_OOO_2_OK', 'order_id': 'order_OOO_2', 'amount': 25000, 'currency': 'INR'}
            }
        },
    }).encode('utf-8')
    ok_after = anon.post(
        '/api/webhooks/razorpay/',
        data=cap_after,
        content_type='application/json',
        HTTP_X_RAZORPAY_SIGNATURE=_sign_webhook(cap_after, settings.RAZORPAY_WEBHOOK_SECRET),
        HTTP_X_RAZORPAY_EVENT_ID='evt_ooo_b2_cap',
    )
    assert ok_after.status_code == 200
    assert Booking.objects.get(pk=b2_id).status == Booking.Status.CONFIRMED
    assert Payment.objects.get(razorpay_order_id='order_OOO_2').status == Payment.Status.CAPTURED
    assert Ticket.objects.filter(booking_id=b2_id).count() == 1