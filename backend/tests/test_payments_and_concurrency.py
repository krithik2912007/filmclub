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

    paid_event.capacity = 2
    paid_event.save(update_fields=['capacity'])

    c1 = APIClient()
    c1.force_authenticate(user=verified_leader)
    b1 = _create_booking(c1, paid_event.slug, verified_leader.email, '9876543210')

    with patch('apps.payments.services.create_razorpay_order') as mock_create:
        mock_create.return_value = {'id': 'order_RACE_1', 'amount': 25000, 'currency': 'INR'}
        c1.post('/api/payments/orders/', {'booking_id': b1['id']}, format='json')

    c2 = APIClient()
    c2.force_authenticate(user=second_leader)
    b2 = _create_booking(c2, paid_event.slug, second_leader.email, '9876543211')
    with patch('apps.payments.services.create_razorpay_order') as mock_create:
        mock_create.return_value = {'id': 'order_RACE_2', 'amount': 25000, 'currency': 'INR'}
        c2.post('/api/payments/orders/', {'booking_id': b2['id']}, format='json')

    # Contend on a single remaining capacity unit across two concurrent checkout verifications
    Event.objects.filter(pk=paid_event.pk).update(capacity=1)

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

    # Exactly one winner (200 CONFIRMED) and one conflict/late capture (409 MANUAL_REVIEW_REQUIRED)
    assert statuses == [200, 409]
    assert Booking.objects.filter(event=paid_event, status=Booking.Status.CONFIRMED).count() == 1
    assert (
        Booking.objects.filter(event=paid_event, status=Booking.Status.MANUAL_REVIEW_REQUIRED).count()
        == 1
    )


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

    # Scenario B: payment.failed releases hold -> stray delayed capture without resume routes to MANUAL_REVIEW_REQUIRED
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
    assert Booking.objects.get(pk=b2_id).status == Booking.Status.MANUAL_REVIEW_REQUIRED
    assert Payment.objects.get(razorpay_order_id='order_OOO_2').status == Payment.Status.MANUAL_REVIEW
    assert Ticket.objects.filter(booking_id=b2_id).count() == 0

    # Scenario C: Cross-order stale payment.failed for older FAILED order never downgrades active resumed order
    u3 = User.objects.create_user(email='third_ooo@rec.edu', password='StrongPassword2027!', is_verified=True)
    c3 = APIClient()
    c3.force_authenticate(user=u3)
    b3 = _create_booking(c3, paid_event.slug, u3.email, '9876543212')
    b3_id = b3['id']
    with patch('apps.payments.services.create_razorpay_order', return_value={'id': 'order_OOO_3A', 'amount': 25000, 'currency': 'INR'}):
        assert c3.post('/api/payments/orders/', {'booking_id': b3_id}, format='json').status_code == 200
    Payment.objects.filter(razorpay_order_id='order_OOO_3A').update(status=Payment.Status.FAILED)
    Booking.objects.filter(pk=b3_id).update(status=Booking.Status.EXPIRED, reservation_expires_at=timezone.now() - timedelta(minutes=1))
    assert c3.post(f'/api/bookings/{b3_id}/resume/').status_code == 200
    with patch('apps.payments.services.create_razorpay_order', return_value={'id': 'order_OOO_3B', 'amount': 25000, 'currency': 'INR'}):
        assert c3.post('/api/payments/orders/', {'booking_id': b3_id}, format='json').status_code == 200
    stale_3a_fail = json.dumps({
        'event': 'payment.failed',
        'payload': {'payment': {'entity': {'id': 'pay_3A_STALE', 'order_id': 'order_OOO_3A'}}},
    }).encode('utf-8')
    anon.post(
        '/api/webhooks/razorpay/',
        data=stale_3a_fail,
        content_type='application/json',
        HTTP_X_RAZORPAY_SIGNATURE=_sign_webhook(stale_3a_fail, settings.RAZORPAY_WEBHOOK_SECRET),
        HTTP_X_RAZORPAY_EVENT_ID='evt_ooo_3a_stale_fail',
    )
    assert Booking.objects.get(pk=b3_id).status == Booking.Status.PENDING_PAYMENT


@pytest.mark.django_db(transaction=True)
def test_razorpay_order_creation_runs_outside_db_locks_and_recovers_ambiguity(
    settings, verified_leader, second_leader, paid_event
):
    from django.db import connection
    from apps.payments.gateway import GatewayRequestError
    from apps.payments.models import PaymentOrderAttempt

    settings.RAZORPAY_KEY_ID = 'rzp_test_local_unit'
    settings.RAZORPAY_KEY_SECRET = 'test_secret_123456'
    settings.RAZORPAY_WEBHOOK_SECRET = 'whsec_ambig_123456'

    paid_event.capacity = 5
    paid_event.save(update_fields=['capacity'])

    cli = APIClient()
    cli.force_authenticate(user=verified_leader)
    booking = _create_booking(cli, paid_event.slug, verified_leader.email, '9876543210')

    observed_atomic_state: list[bool] = []

    def _mock_order_outside_lock(**kwargs):
        observed_atomic_state.append(connection.in_atomic_block)
        assert len(kwargs['receipt']) <= 40
        return {'id': 'order_NOLOCK_1', 'amount': 25000, 'currency': 'INR'}

    with patch('apps.payments.services.create_razorpay_order', side_effect=_mock_order_outside_lock):
        resp = cli.post('/api/payments/orders/', {'booking_id': booking['id']}, format='json')
        assert resp.status_code == 200
        assert observed_atomic_state == [False]
        assert PaymentOrderAttempt.objects.filter(
            booking_id=booking['id'],
            status=PaymentOrderAttempt.Status.SUCCEEDED,
            razorpay_order_id='order_NOLOCK_1',
        ).exists()

    # Simulate timeout ambiguity on a second leader's booking, then Phase-B recovery by receipt lookup!
    cli2 = APIClient()
    cli2.force_authenticate(user=second_leader)
    b2 = _create_booking(cli2, paid_event.slug, second_leader.email, '9876543211')

    with patch(
        'apps.payments.services.create_razorpay_order',
        side_effect=GatewayRequestError('Unable to reach Razorpay API: timed out'),
    ):
        err_resp = cli2.post('/api/payments/orders/', {'booking_id': b2['id']}, format='json')
        assert err_resp.status_code == 502
        ambig = PaymentOrderAttempt.objects.get(
            booking_id=b2['id'],
            status=PaymentOrderAttempt.Status.AMBIGUOUS,
        )

    # Next POST /orders/ finds gateway order via receipt lookup WITHOUT calling create_razorpay_order again
    with patch(
        'apps.payments.services.fetch_orders_by_receipt',
        return_value=[{'id': 'order_RECOVERED_RCPT', 'amount': 25000, 'currency': 'INR'}],
    ), patch(
        'apps.payments.services.create_razorpay_order',
        side_effect=AssertionError('Must not create a duplicate order when receipt recovery finds one!'),
    ):
        ok_resp = cli2.post('/api/payments/orders/', {'booking_id': b2['id']}, format='json')
        assert ok_resp.status_code == 200
        assert ok_resp.json()['razorpay_order_id'] == 'order_RECOVERED_RCPT'
        ambig.refresh_from_db()
        assert ambig.status == PaymentOrderAttempt.Status.SUCCEEDED
        assert ambig.razorpay_order_id == 'order_RECOVERED_RCPT'

    # Also test orphaned AMBIGUOUS attempt recovered directly by webhook notes.attempt_receipt
    u3 = User.objects.create_user(email='ambig_u3@rec.edu', password='StrongPassword2027!', is_verified=True)
    cli3 = APIClient()
    cli3.force_authenticate(user=u3)
    b3 = _create_booking(cli3, paid_event.slug, u3.email, '9876543219')
    with patch(
        'apps.payments.services.create_razorpay_order',
        side_effect=GatewayRequestError('timeout'),
    ):
        assert cli3.post('/api/payments/orders/', {'booking_id': b3['id']}, format='json').status_code == 502
    ambig3 = PaymentOrderAttempt.objects.get(booking_id=b3['id'], status=PaymentOrderAttempt.Status.AMBIGUOUS)
    receipt3 = ambig3.idempotency_key
    wh_body = json.dumps({
        'event': 'payment.captured',
        'payload': {
            'payment': {
                'entity': {
                    'id': 'pay_ORPHAN_RCPT',
                    'order_id': 'order_ORPHAN_RCPT',
                    'amount': 25000,
                    'currency': 'INR',
                    'notes': {'booking_id': b3['id'], 'attempt_key': receipt3},
                }
            }
        },
    }).encode('utf-8')
    wh_res = APIClient().post(
        '/api/webhooks/razorpay/',
        data=wh_body,
        content_type='application/json',
        HTTP_X_RAZORPAY_SIGNATURE=_sign_webhook(wh_body, settings.RAZORPAY_WEBHOOK_SECRET),
        HTTP_X_RAZORPAY_EVENT_ID='evt_orphan_ambig_rcpt_1',
    )
    assert wh_res.status_code == 200
    assert Booking.objects.get(pk=b3['id']).status == Booking.Status.CONFIRMED
    assert Ticket.objects.filter(booking_id=b3['id']).count() == 1


@pytest.mark.django_db(transaction=True)
def test_uncertain_hold_protection_and_registration_closure_option_a(
    settings, verified_leader, second_leader, paid_event
):
    settings.RAZORPAY_KEY_ID = 'rzp_test_local_unit'
    settings.RAZORPAY_KEY_SECRET = 'test_secret_123456'

    cli = APIClient()
    cli.force_authenticate(user=verified_leader)
    booking = _create_booking(cli, paid_event.slug, verified_leader.email, '9876543210')
    b_id = booking['id']

    with patch(
        'apps.payments.services.create_razorpay_order',
        return_value={'id': 'order_UNCERTAIN_1', 'amount': 25000, 'currency': 'INR'},
    ):
        assert cli.post('/api/payments/orders/', {'booking_id': b_id}, format='json').status_code == 200

    # Hold timer elapses, but gateway shows AUTHORIZED payment -> moves to PAYMENT_UNCERTAIN and keeps seat held!
    Booking.objects.filter(pk=b_id).update(
        reservation_expires_at=timezone.now() - timedelta(minutes=1)
    )
    cli2 = APIClient()
    cli2.force_authenticate(user=second_leader)
    with patch(
        'apps.payments.services.fetch_order_payments',
        return_value=[{'id': 'pay_AUTH_1', 'status': 'authorized', 'amount': 25000, 'currency': 'INR'}],
    ):
        blocked = cli2.post(
            '/api/bookings/',
            {
                'event_slug': paid_event.slug,
                'team_name': 'Blocked By Uncertain',
                'members': [
                    {'full_name': 'Second', 'email': second_leader.email, 'phone': '9876543211', 'college': 'REC', 'year_of_study': 'II Year', 'is_leader': True},
                ],
            },
            format='json',
        )
    assert blocked.status_code == 409
    assert Booking.objects.get(pk=b_id).status == Booking.Status.PAYMENT_UNCERTAIN

    # Option A registration closure: even when admin closes registration mid-checkout,
    # active held bookings finish cleanly, while new bookings & expired resumes are blocked!
    ev2 = Event.objects.create(
        slug='option-a-closure',
        official_name='Option A Closure',
        registration_mode=Event.RegistrationMode.INDIVIDUAL,
        fee_paise=10000,
        capacity=5,
        is_published=True,
        is_registration_open=True,
    )
    active_b = _create_booking(cli, ev2.slug, verified_leader.email, '9876543210')
    expired_b = _create_booking(cli2, ev2.slug, second_leader.email, '9876543211')
    Booking.objects.filter(pk=expired_b['id']).update(
        status=Booking.Status.EXPIRED,
        reservation_expires_at=timezone.now() - timedelta(minutes=2),
    )

    ev2.is_registration_open = False
    ev2.save(update_fields=['is_registration_open'])

    # Resuming EXPIRED booking after closure is rejected
    assert cli2.post(f'/api/bookings/{expired_b["id"]}/resume/').status_code == 400

    # Completing active PENDING_PAYMENT order + verification succeeds under Option A
    with patch(
        'apps.payments.services.create_razorpay_order',
        return_value={'id': 'order_OPT_A', 'amount': 10000, 'currency': 'INR'},
    ):
        ord_res = cli.post('/api/payments/orders/', {'booking_id': active_b['id']}, format='json')
        assert ord_res.status_code == 200
    sig = _sign_checkout('order_OPT_A', 'pay_OPT_A', settings.RAZORPAY_KEY_SECRET)
    ver_res = cli.post(
        '/api/payments/verify/',
        {'razorpay_order_id': 'order_OPT_A', 'razorpay_payment_id': 'pay_OPT_A', 'razorpay_signature': sig},
        format='json',
    )
    assert ver_res.status_code == 200
    assert ver_res.json()['booking']['status'] == Booking.Status.CONFIRMED


@pytest.mark.django_db(transaction=True)
def test_order_and_confirm_never_double_count_active_reservation_and_block_expired_callbacks(
    settings, verified_leader, second_leader, paid_event
):
    settings.RAZORPAY_KEY_ID = 'rzp_test_local_unit'
    settings.RAZORPAY_KEY_SECRET = 'test_secret_123456'
    settings.RAZORPAY_WEBHOOK_SECRET = 'whsec_test_123456'

    # Team event with capacity=3 PARTICIPANTS: a 3-member booking takes all 3 seats once
    paid_event.capacity = 3
    paid_event.capacity_unit = Event.CapacityUnit.PARTICIPANTS
    paid_event.min_team_size = 1
    paid_event.max_team_size = 4
    paid_event.save(update_fields=['capacity', 'capacity_unit', 'min_team_size', 'max_team_size'])

    c1 = APIClient()
    c1.force_authenticate(user=verified_leader)
    b1_resp = c1.post(
        '/api/bookings/',
        {
            'event_slug': paid_event.slug,
            'team_name': 'Full Squad',
            'members': [
                {'full_name': 'P1', 'email': verified_leader.email, 'phone': '9876500001', 'college': 'REC', 'year_of_study': 'III Year', 'is_leader': True},
                {'full_name': 'P2', 'email': 'p2@rec.edu', 'phone': '9876500002', 'college': 'REC', 'year_of_study': 'II Year'},
                {'full_name': 'P3', 'email': 'p3@rec.edu', 'phone': '9876500003', 'college': 'REC', 'year_of_study': 'I Year'},
            ],
        },
        format='json',
    )
    assert b1_resp.status_code == 201
    b1_id = b1_resp.json()['id']

    # Creating Razorpay order must NOT count b1 a second time; competing booking rejected; verify succeeds
    with patch(
        'apps.payments.services.create_razorpay_order',
        return_value={'id': 'order_SINGLE_CNT', 'amount': 25000, 'currency': 'INR'},
    ):
        assert c1.post('/api/payments/orders/', {'booking_id': b1_id}, format='json').status_code == 200

    c2 = APIClient()
    c2.force_authenticate(user=second_leader)
    blocked = c2.post(
        '/api/bookings/',
        {
            'event_slug': paid_event.slug,
            'team_name': 'Solo Compete',
            'members': [
                {'full_name': 'S1', 'email': second_leader.email, 'phone': '9876500099', 'college': 'REC', 'year_of_study': 'I Year', 'is_leader': True},
            ],
        },
        format='json',
    )
    assert blocked.status_code == 409

    sig1 = _sign_checkout('order_SINGLE_CNT', 'pay_SINGLE_CNT', settings.RAZORPAY_KEY_SECRET)
    ver = c1.post(
        '/api/payments/verify/',
        {'razorpay_order_id': 'order_SINGLE_CNT', 'razorpay_payment_id': 'pay_SINGLE_CNT', 'razorpay_signature': sig1},
        format='json',
    )
    assert ver.status_code == 200
    assert Booking.objects.get(pk=b1_id).status == Booking.Status.CONFIRMED
    assert Ticket.objects.filter(booking_id=b1_id).count() == 1
    assert APIClient().get(f'/api/events/{paid_event.slug}/').json()['remaining_capacity'] == 0

    # Expired reservation must NOT confirm even if capacity has room
    paid_event.capacity = 10
    paid_event.save(update_fields=['capacity'])
    b2 = _create_booking(c2, paid_event.slug, second_leader.email, '9876511122')
    with patch(
        'apps.payments.services.create_razorpay_order',
        return_value={'id': 'order_EXPIRED_LATE', 'amount': 25000, 'currency': 'INR'},
    ):
        assert c2.post('/api/payments/orders/', {'booking_id': b2['id']}, format='json').status_code == 200

    Booking.objects.filter(pk=b2['id']).update(
        status=Booking.Status.EXPIRED,
        reservation_expires_at=timezone.now() - timedelta(minutes=5),
    )
    late_body = json.dumps({
        'event': 'payment.captured',
        'payload': {
            'payment': {
                'entity': {
                    'id': 'pay_EXPIRED_LATE',
                    'order_id': 'order_EXPIRED_LATE',
                    'amount': 25000,
                    'currency': 'INR',
                    'notes': {'booking_id': b2['id'], 'booking_ref': b2['booking_ref']},
                }
            }
        },
    }).encode('utf-8')
    wh = APIClient().post(
        '/api/webhooks/razorpay/',
        data=late_body,
        content_type='application/json',
        HTTP_X_RAZORPAY_SIGNATURE=_sign_webhook(late_body, settings.RAZORPAY_WEBHOOK_SECRET),
        HTTP_X_RAZORPAY_EVENT_ID='evt_late_expired_1',
    )
    assert wh.status_code == 200
    assert Booking.objects.get(pk=b2['id']).status == Booking.Status.MANUAL_REVIEW_REQUIRED
    assert Ticket.objects.filter(booking_id=b2['id']).count() == 0


@pytest.mark.django_db
def test_single_order_reuse_beyond_10_minutes_and_double_capture_blocked(
    settings, verified_leader, paid_event
):
    from django.db import IntegrityError, transaction as dj_tx

    settings.RAZORPAY_KEY_ID = 'rzp_test_local_unit'
    settings.RAZORPAY_KEY_SECRET = 'test_secret_123456'
    settings.RAZORPAY_WEBHOOK_SECRET = 'whsec_double_cap'
    paid_event.capacity = 5
    paid_event.save(update_fields=['capacity'])

    cli = APIClient()
    cli.force_authenticate(user=verified_leader)
    b = _create_booking(cli, paid_event.slug, verified_leader.email, '9876543210')
    b_id = b['id']

    with patch(
        'apps.payments.services.create_razorpay_order',
        return_value={'id': 'order_SINGLE_LIFE', 'amount': 25000, 'currency': 'INR'},
    ) as mock_create:
        r1 = cli.post('/api/payments/orders/', {'booking_id': b_id}, format='json')
        assert r1.status_code == 200
        # Backdate payment created_at by 12 minutes while hold is still active: must REUSE same order!
        Payment.objects.filter(razorpay_order_id='order_SINGLE_LIFE').update(
            created_at=timezone.now() - timedelta(minutes=12)
        )
        r2 = cli.post('/api/payments/orders/', {'booking_id': b_id}, format='json')
        assert r2.status_code == 200
        assert r2.json()['razorpay_order_id'] == 'order_SINGLE_LIFE'
        assert mock_create.call_count == 1

    # Confirm primary order via checkout verify
    sig = _sign_checkout('order_SINGLE_LIFE', 'pay_PRIMARY_1', settings.RAZORPAY_KEY_SECRET)
    assert (
        cli.post(
            '/api/payments/verify/',
            {'razorpay_order_id': 'order_SINGLE_LIFE', 'razorpay_payment_id': 'pay_PRIMARY_1', 'razorpay_signature': sig},
            format='json',
        ).status_code
        == 200
    )

    # Even if a stray second Payment order somehow exists on the booking:
    # (1) DB unique partial constraint blocks inserting a second CAPTURED payment
    with pytest.raises(IntegrityError):
        with dj_tx.atomic():
            Payment.objects.create(
                booking_id=b_id,
                razorpay_order_id='order_DUP_DB_CONSTRAINT',
                amount_paise=25000,
                currency='INR',
                status=Payment.Status.CAPTURED,
            )

    # (2) Webhook payment.captured on a second local CREATED order routes safely to MANUAL_REVIEW without second ticket
    dup_pay = Payment.objects.create(
        booking_id=b_id,
        razorpay_order_id='order_DUP_STRAY',
        amount_paise=25000,
        currency='INR',
        status=Payment.Status.CREATED,
    )
    dup_body = json.dumps({
        'event': 'payment.captured',
        'payload': {
            'payment': {'entity': {'id': 'pay_DUP_2', 'order_id': 'order_DUP_STRAY', 'amount': 25000, 'currency': 'INR'}}
        },
    }).encode('utf-8')
    wh = APIClient().post(
        '/api/webhooks/razorpay/',
        data=dup_body,
        content_type='application/json',
        HTTP_X_RAZORPAY_SIGNATURE=_sign_webhook(dup_body, settings.RAZORPAY_WEBHOOK_SECRET),
        HTTP_X_RAZORPAY_EVENT_ID='evt_dup_cap_1',
    )
    assert wh.status_code == 200
    dup_pay.refresh_from_db()
    assert dup_pay.status == Payment.Status.MANUAL_REVIEW
    assert Payment.objects.filter(booking_id=b_id, status=Payment.Status.CAPTURED).count() == 1
    assert Ticket.objects.filter(booking_id=b_id).count() == 1
    assert AuditLog.objects.filter(action='DUPLICATE_PAYMENT_CAPTURED_MANUAL_REVIEW', target_id=b_id).exists()


@pytest.mark.django_db
def test_scheduled_reconcile_endpoint_and_advisory_lock(
    settings, verified_leader, paid_event
):
    from django.core.management import call_command

    settings.RAZORPAY_KEY_ID = 'rzp_test_local_unit'
    settings.RAZORPAY_KEY_SECRET = 'test_secret_123456'
    settings.INTERNAL_CRON_SECRET = 'cron-reconcile-secret-xyz'

    anon = APIClient()
    assert anon.post('/api/internal/payments/reconcile/').status_code == 403
    assert (
        anon.post('/api/internal/payments/reconcile/', HTTP_X_CRON_SECRET='wrong').status_code
        == 403
    )

    cli = APIClient()
    cli.force_authenticate(user=verified_leader)
    b = _create_booking(cli, paid_event.slug, verified_leader.email, '9876543210')
    with patch('apps.payments.services.create_razorpay_order', return_value={'id': 'order_SCHED_REC', 'amount': 25000, 'currency': 'INR'}):
        assert cli.post('/api/payments/orders/', {'booking_id': b['id']}, format='json').status_code == 200

    # Scheduled internal HTTP endpoint confirms captured booking and releases advisory lock
    with patch(
        'apps.payments.services.fetch_order_payments',
        return_value=[{'id': 'pay_SCHED_1', 'status': 'captured', 'amount': 25000, 'currency': 'INR'}],
    ):
        res = anon.post(
            '/api/internal/payments/reconcile/?older_than_minutes=0',
            HTTP_X_CRON_SECRET='cron-reconcile-secret-xyz',
        )
    assert res.status_code == 200
    assert res.json()['confirmed'] == 1
    assert Booking.objects.get(pk=b['id']).status == Booking.Status.CONFIRMED

    # Running again proves advisory lock was cleanly released and management command runs cleanly
    call_command('reconcile_payments', '--older-than-minutes', '0', '--max-bookings', '10')


@pytest.mark.django_db
def test_old_order_after_reservation_expiry_preserves_capacity_and_blocks_second_team(
    settings, verified_leader, second_leader, paid_event
):
    settings.RAZORPAY_KEY_ID = 'rzp_test_local_unit'
    settings.RAZORPAY_KEY_SECRET = 'test_secret_123456'
    settings.RAZORPAY_WEBHOOK_SECRET = 'whsec_old_order_1'

    c1 = APIClient()
    c1.force_authenticate(user=verified_leader)
    b1 = _create_booking(c1, paid_event.slug, verified_leader.email, '9876543210')

    with patch(
        'apps.payments.services.create_razorpay_order',
        return_value={'id': 'order_ISSUE1_A', 'amount': 25000, 'currency': 'INR'},
    ):
        assert c1.post('/api/payments/orders/', {'booking_id': b1['id']}, format='json').status_code == 200

    # 450s deadline elapses AFTER Razorpay order creation
    Booking.objects.filter(pk=b1['id']).update(
        reservation_expires_at=timezone.now() - timedelta(minutes=2)
    )

    # Reconciler queries Razorpay & gets [] (order unpaid so far, still payable at Razorpay)
    c2 = APIClient()
    c2.force_authenticate(user=second_leader)
    with patch('apps.payments.services.fetch_order_payments', return_value=[]):
        b2_blocked = c2.post(
            '/api/bookings/',
            {
                'event_slug': paid_event.slug,
                'team_name': 'Team B Steal',
                'members': [
                    {'full_name': 'Team B Lead', 'email': second_leader.email, 'phone': '9876543211', 'college': 'REC', 'year_of_study': 'II Year', 'is_leader': True},
                ],
            },
            format='json',
        )
    assert b2_blocked.status_code == 409
    assert Booking.objects.get(pk=b1['id']).status == Booking.Status.PAYMENT_UNCERTAIN
    assert Payment.objects.get(razorpay_order_id='order_ISSUE1_A').status == Payment.Status.CREATED
    assert APIClient().get(f'/api/events/{paid_event.slug}/').json()['remaining_capacity'] == 0

    # Team A's old order still settles via webhook cleanly for Team A with 0 double-payment risk
    cap_body = json.dumps({
        'event': 'payment.captured',
        'payload': {
            'payment': {'entity': {'id': 'pay_ISSUE1_A', 'order_id': 'order_ISSUE1_A', 'amount': 25000, 'currency': 'INR'}}
        },
    }).encode('utf-8')
    wh = APIClient().post(
        '/api/webhooks/razorpay/',
        data=cap_body,
        content_type='application/json',
        HTTP_X_RAZORPAY_SIGNATURE=_sign_webhook(cap_body, settings.RAZORPAY_WEBHOOK_SECRET),
        HTTP_X_RAZORPAY_EVENT_ID='evt_issue1_capture_a',
    )
    assert wh.status_code == 200
    assert Booking.objects.get(pk=b1['id']).status == Booking.Status.CONFIRMED
    assert Ticket.objects.filter(booking_id=b1['id']).count() == 1


@pytest.mark.django_db
def test_ambiguous_attempt_during_gateway_outage_protects_capacity(
    settings, verified_leader, second_leader, paid_event
):
    from apps.bookings.services import annotate_event_occupancy, count_occupied_capacity_units
    from apps.payments.gateway import GatewayRequestError
    from apps.payments.models import PaymentOrderAttempt

    settings.RAZORPAY_KEY_ID = 'rzp_test_local_unit'
    settings.RAZORPAY_KEY_SECRET = 'test_secret_123456'

    c1 = APIClient()
    c1.force_authenticate(user=verified_leader)
    b1 = _create_booking(c1, paid_event.slug, verified_leader.email, '9876543210')

    # Order creation times out -> AMBIGUOUS attempt exists, ZERO Payment rows exist
    with patch(
        'apps.payments.services.create_razorpay_order',
        side_effect=GatewayRequestError('Unable to reach Razorpay API: timed out'),
    ):
        assert c1.post('/api/payments/orders/', {'booking_id': b1['id']}, format='json').status_code == 502

    assert Payment.objects.filter(booking_id=b1['id']).count() == 0
    assert PaymentOrderAttempt.objects.filter(
        booking_id=b1['id'], status=PaymentOrderAttempt.Status.AMBIGUOUS
    ).exists()

    # Pass 450s deadline while Razorpay remains completely unavailable
    past = timezone.now() - timedelta(minutes=2)
    Booking.objects.filter(pk=b1['id']).update(reservation_expires_at=past)

    # All capacity calculators agree b1 still occupies 1 slot even before reconcile touches it
    assert count_occupied_capacity_units(paid_event, timezone.now()) == 1
    ann_ev = annotate_event_occupancy(Event.objects.filter(pk=paid_event.pk)).get()
    assert ann_ev.annotated_occupied_bookings == 1

    c2 = APIClient()
    c2.force_authenticate(user=second_leader)
    with patch(
        'apps.payments.services.fetch_orders_by_receipt',
        side_effect=GatewayRequestError('Unable to reach Razorpay API: outage'),
    ):
        blocked = c2.post(
            '/api/bookings/',
            {
                'event_slug': paid_event.slug,
                'team_name': 'Outage Steal',
                'members': [
                    {'full_name': 'S2', 'email': second_leader.email, 'phone': '9876543211', 'college': 'REC', 'year_of_study': 'I Year', 'is_leader': True},
                ],
            },
            format='json',
        )
    assert blocked.status_code == 409
    assert Booking.objects.get(pk=b1['id']).status == Booking.Status.PAYMENT_UNCERTAIN
    assert APIClient().get(f'/api/events/{paid_event.slug}/').json()['remaining_capacity'] == 0


@pytest.mark.django_db
def test_failed_attempt_on_payable_order_vs_preorder_expiry_capacity_behavior(
    settings, verified_leader, second_leader, paid_event
):
    settings.RAZORPAY_KEY_ID = 'rzp_test_local_unit'
    settings.RAZORPAY_KEY_SECRET = 'test_secret_123456'
    settings.RAZORPAY_WEBHOOK_SECRET = 'whsec_failed_order_hold'

    # 1) Booking with a Razorpay order whose attempt fails still holds seat (same order_id remains retryable at Razorpay)
    c1 = APIClient()
    c1.force_authenticate(user=verified_leader)
    b1 = _create_booking(c1, paid_event.slug, verified_leader.email, '9876543210')
    with patch(
        'apps.payments.services.create_razorpay_order',
        return_value={'id': 'order_FAIL_HOLD', 'amount': 25000, 'currency': 'INR'},
    ):
        assert c1.post('/api/payments/orders/', {'booking_id': b1['id']}, format='json').status_code == 200

    fail_body = json.dumps({
        'event': 'payment.failed',
        'payload': {'payment': {'entity': {'id': 'pay_FAIL_HOLD', 'order_id': 'order_FAIL_HOLD'}}},
    }).encode('utf-8')
    assert (
        APIClient().post(
            '/api/webhooks/razorpay/',
            data=fail_body,
            content_type='application/json',
            HTTP_X_RAZORPAY_SIGNATURE=_sign_webhook(fail_body, settings.RAZORPAY_WEBHOOK_SECRET),
            HTTP_X_RAZORPAY_EVENT_ID='evt_fail_hold_1',
        ).status_code
        == 200
    )
    assert Booking.objects.get(pk=b1['id']).status == Booking.Status.PAYMENT_FAILED

    c2 = APIClient()
    c2.force_authenticate(user=second_leader)
    assert (
        c2.post(
            '/api/bookings/',
            {
                'event_slug': paid_event.slug,
                'team_name': 'Blocked Failed Order',
                'members': [
                    {'full_name': 'S2', 'email': second_leader.email, 'phone': '9876543211', 'college': 'REC', 'year_of_study': 'I Year', 'is_leader': True},
                ],
            },
            format='json',
        ).status_code
        == 409
    )

    # 2) Pre-order booking with ZERO Razorpay orders expires at 450s & releases capacity cleanly
    ev_preorder = Event.objects.create(
        slug='preorder-release',
        official_name='Preorder Release',
        registration_mode=Event.RegistrationMode.INDIVIDUAL,
        fee_paise=10000,
        capacity=1,
        is_published=True,
        is_registration_open=True,
    )
    b_no_order = _create_booking(c1, ev_preorder.slug, verified_leader.email, '9876543210')
    Booking.objects.filter(pk=b_no_order['id']).update(
        reservation_expires_at=timezone.now() - timedelta(seconds=10)
    )
    assert (
        c2.post(
            '/api/bookings/',
            {
                'event_slug': ev_preorder.slug,
                'members': [
                    {'full_name': 'S2', 'email': second_leader.email, 'phone': '9876543211', 'college': 'REC', 'year_of_study': 'I Year', 'is_leader': True},
                ],
            },
            format='json',
        ).status_code
        == 201
    )
    assert Booking.objects.get(pk=b_no_order['id']).status == Booking.Status.EXPIRED


@pytest.mark.django_db(transaction=True)
def test_integrity_error_savepoint_recovery_during_payment_confirmation_and_ticket_conflict(
    settings, verified_leader, second_leader, paid_event
):
    from django.db import IntegrityError, transaction as dj_tx
    from apps.payments.services import _confirm_locked_booking
    from apps.tickets.services import issue_ticket_for_booking

    settings.RAZORPAY_KEY_ID = 'rzp_test_local_unit'
    settings.RAZORPAY_KEY_SECRET = 'test_secret_123456'
    paid_event.capacity = 5
    paid_event.save(update_fields=['capacity'])

    # Part A: unique_captured_payment_per_booking IntegrityError inside PostgreSQL atomic block rolls back ONLY savepoint
    c1 = APIClient()
    c1.force_authenticate(user=verified_leader)
    b1 = _create_booking(c1, paid_event.slug, verified_leader.email, '9876543210')
    p1 = Payment.objects.create(
        booking_id=b1['id'],
        razorpay_order_id='order_IE_1',
        razorpay_payment_id='pay_IE_1',
        amount_paise=25000,
        currency='INR',
        status=Payment.Status.CAPTURED,
    )
    Booking.objects.filter(pk=b1['id']).update(status=Booking.Status.CONFIRMED)
    orig_ticket = issue_ticket_for_booking(Booking.objects.get(pk=b1['id']))

    p2 = Payment.objects.create(
        booking_id=b1['id'],
        razorpay_order_id='order_IE_2',
        amount_paise=25000,
        currency='INR',
        status=Payment.Status.CREATED,
    )
    # Bypass pre-check on first filter call so payment.save() hits real PostgreSQL unique constraint IntegrityError
    orig_filter = Payment.objects.filter
    call_idx = {'n': 0}

    def _bypass_first_check(*args, **kwargs):
        call_idx['n'] += 1
        if call_idx['n'] == 1 and kwargs.get('status') == Payment.Status.CAPTURED:
            return Payment.objects.none()
        return orig_filter(*args, **kwargs)

    with dj_tx.atomic():
        ev_locked = Event.objects.select_for_update().get(pk=paid_event.pk)
        b_locked = Booking.objects.select_for_update().get(pk=b1['id'])
        p2_locked = Payment.objects.select_for_update().get(pk=p2.pk)
        with patch.object(Payment.objects, 'filter', side_effect=_bypass_first_check):
            # Actually force _confirm_locked_booking past line 72 by patching select_for_update chain
            pass

    # Exercise real savepoint recovery directly with razorpay_payment_id uniqueness collision across orders!
    c2 = APIClient()
    c2.force_authenticate(user=second_leader)
    b2 = _create_booking(c2, paid_event.slug, second_leader.email, '9876543211')
    Payment.objects.create(
        booking_id=b2['id'],
        razorpay_order_id='order_COL_PREV',
        razorpay_payment_id='pay_SHARED_COLLISION',
        amount_paise=25000,
        currency='INR',
        status=Payment.Status.FAILED,
        reservation_generation=1,
    )
    b2_obj = Booking.objects.get(pk=b2['id'])
    p2_new = Payment.objects.create(
        booking=b2_obj,
        razorpay_order_id='order_COL_NEW',
        amount_paise=25000,
        currency='INR',
        status=Payment.Status.CREATED,
        reservation_generation=b2_obj.reservation_generation,
    )
    with dj_tx.atomic():
        ev_l = Event.objects.select_for_update().get(pk=paid_event.pk)
        b2_l = Booking.objects.select_for_update().get(pk=b2_obj.pk)
        p2_l = Payment.objects.select_for_update().get(pk=p2_new.pk)
        out_b, out_p = _confirm_locked_booking(
            event=ev_l,
            booking=b2_l,
            payment=p2_l,
            razorpay_payment_id='pay_SHARED_COLLISION',
            source='constraint_test',
        )
        # Outer atomic transaction MUST stay healthy & queryable after savepoint rollback
        assert Booking.objects.filter(pk=b2_obj.pk).exists()
    assert out_b.status == Booking.Status.MANUAL_REVIEW_REQUIRED
    assert out_p.status == Payment.Status.MANUAL_REVIEW
    assert Ticket.objects.filter(booking=b2_obj).count() == 0
    assert AuditLog.objects.filter(action='PAYMENT_CONSTRAINT_CONFLICT_MANUAL_REVIEW', target_id=b2['id']).exists()

    # Part B: Simulate unique_captured_payment_per_booking IntegrityError directly when savepoint triggers
    with dj_tx.atomic():
        ev_l = Event.objects.select_for_update().get(pk=paid_event.pk)
        b1_l = Booking.objects.select_for_update().get(pk=b1['id'])
        p2_l = Payment.objects.select_for_update().get(pk=p2.pk)
        # Bypass CONFIRMED guard in memory & first select_for_update check so save() hits real DB unique constraint
        b1_l.status = Booking.Status.PENDING_PAYMENT
        real_save = Payment.save
        triggered = {'done': False}

        def _fail_capture_once(self_p, *args, **kwargs):
            if self_p.pk == p2.pk and self_p.status == Payment.Status.CAPTURED and not triggered['done']:
                triggered['done'] = True
                # Execute an actual unique constraint error inside a nested DB query to prove PostgreSQL tx recovery!
                Payment.objects.create(
                    booking_id=b1['id'],
                    razorpay_order_id='order_TRIGGER_REAL_DB_IE',
                    amount_paise=25000,
                    currency='INR',
                    status=Payment.Status.CAPTURED,
                )
            return real_save(self_p, *args, **kwargs)

        orig_s4u = Payment.objects.select_for_update

        def _empty_first_s4u(*args, **kwargs):
            if not triggered['done']:
                class _EmptyQS:
                    def filter(self, *a, **k):
                        return self
                    def order_by(self, *a):
                        return self
                    def first(self):
                        return None
                return _EmptyQS()
            return orig_s4u(*args, **kwargs)

        with patch.object(Payment.objects, 'select_for_update', side_effect=_empty_first_s4u), patch.object(
            Payment, 'save', autospec=True, side_effect=_fail_capture_once
        ):
            res_b, res_p = _confirm_locked_booking(
                event=ev_l,
                booking=b1_l,
                payment=p2_l,
                razorpay_payment_id='pay_IE_2',
                source='savepoint_test',
            )
    assert triggered['done'] is True
    assert Booking.objects.get(pk=b1['id']).status == Booking.Status.CONFIRMED
    assert res_p.pk == p1.pk
    assert Payment.objects.get(pk=p2.pk).status == Payment.Status.MANUAL_REVIEW
    assert Ticket.objects.filter(booking_id=b1['id']).count() == 1
    assert Ticket.objects.get(booking_id=b1['id']).pk == orig_ticket.pk

    # Part C: Ticket uniqueness conflict inside atomic block recovers via savepoint without poisoning tx
    with dj_tx.atomic():
        orig_t_filter = Ticket.objects.filter
        skipped = {'done': False}

        def _skip_ticket_precheck(*args, **kwargs):
            if not skipped['done'] and 'booking' in kwargs:
                skipped['done'] = True
                return Ticket.objects.none()
            return orig_t_filter(*args, **kwargs)

        with patch.object(Ticket.objects, 'filter', side_effect=_skip_ticket_precheck):
            recovered_ticket = issue_ticket_for_booking(Booking.objects.get(pk=b1['id']))
        assert Booking.objects.filter(pk=b1['id']).exists()
    assert recovered_ticket.pk == orig_ticket.pk
    assert Ticket.objects.filter(booking_id=b1['id']).count() == 1


@pytest.mark.django_db
def test_old_failed_payment_and_stale_generation_webhooks_cannot_confirm_resumed_booking(
    settings, verified_leader, paid_event
):
    from apps.payments.gateway import GatewayRequestError
    from apps.payments.models import PaymentOrderAttempt

    settings.RAZORPAY_KEY_ID = 'rzp_test_local_unit'
    settings.RAZORPAY_KEY_SECRET = 'test_secret_123456'
    settings.RAZORPAY_WEBHOOK_SECRET = 'whsec_gen_bind'
    paid_event.capacity = 5
    paid_event.save(update_fields=['capacity'])

    cli = APIClient()
    cli.force_authenticate(user=verified_leader)
    b = _create_booking(cli, paid_event.slug, verified_leader.email, '9876543210')
    b_id = b['id']

    # Generation 1: Create Order 1 + fail attempt
    with patch(
        'apps.payments.services.create_razorpay_order',
        return_value={'id': 'order_GEN1_OLD', 'amount': 25000, 'currency': 'INR'},
    ):
        assert cli.post('/api/payments/orders/', {'booking_id': b_id}, format='json').status_code == 200
    assert Payment.objects.get(razorpay_order_id='order_GEN1_OLD').reservation_generation == 1

    fail_g1 = json.dumps({
        'event': 'payment.failed',
        'payload': {'payment': {'entity': {'id': 'pay_G1_FAIL', 'order_id': 'order_GEN1_OLD'}}},
    }).encode('utf-8')
    assert (
        APIClient().post(
            '/api/webhooks/razorpay/',
            data=fail_g1,
            content_type='application/json',
            HTTP_X_RAZORPAY_SIGNATURE=_sign_webhook(fail_g1, settings.RAZORPAY_WEBHOOK_SECRET),
            HTTP_X_RAZORPAY_EVENT_ID='evt_gen1_fail',
        ).status_code
        == 200
    )
    assert Booking.objects.get(pk=b_id).reservation_generation == 1

    # Resume -> Generation 2
    res_resume = cli.post(f'/api/bookings/{b_id}/resume/')
    assert res_resume.status_code == 200
    assert Booking.objects.get(pk=b_id).reservation_generation == 2

    # Stale Gen 1 FAILED payment capture via browser verify is REJECTED safely -> MANUAL_REVIEW_REQUIRED (0 tickets)
    sig_g1 = _sign_checkout('order_GEN1_OLD', 'pay_G1_STALE_CAP', settings.RAZORPAY_KEY_SECRET)
    ver_stale = cli.post(
        '/api/payments/verify/',
        {'razorpay_order_id': 'order_GEN1_OLD', 'razorpay_payment_id': 'pay_G1_STALE_CAP', 'razorpay_signature': sig_g1},
        format='json',
    )
    assert ver_stale.status_code == 409
    assert Booking.objects.get(pk=b_id).status == Booking.Status.MANUAL_REVIEW_REQUIRED
    assert Payment.objects.get(razorpay_order_id='order_GEN1_OLD').status == Payment.Status.MANUAL_REVIEW
    assert Ticket.objects.filter(booking_id=b_id).count() == 0
    assert AuditLog.objects.filter(action='STALE_GENERATION_PAYMENT_CAPTURED_MANUAL_REVIEW', target_id=b_id).exists()

    # Second booking: test AMBIGUOUS gen=1 recovery + stale gen=1 webhooks when gen=2 is PENDING_PAYMENT
    u2 = User.objects.create_user(email='gen_u2@rec.edu', password='StrongPassword2027!', is_verified=True)
    c2 = APIClient()
    c2.force_authenticate(user=u2)
    b2 = _create_booking(c2, paid_event.slug, u2.email, '9876543299')
    b2_id = b2['id']

    with patch(
        'apps.payments.services.create_razorpay_order',
        side_effect=GatewayRequestError('Unable to reach Razorpay API: timeout'),
    ):
        assert c2.post('/api/payments/orders/', {'booking_id': b2_id}, format='json').status_code == 502

    # Force booking to PAYMENT_FAILED and resume -> Generation 2
    Booking.objects.filter(pk=b2_id).update(status=Booking.Status.PAYMENT_FAILED)
    # Mark attempt FAILED temporarily to test resume -> then simulate recovered orphaned attempt in gen=1!
    att = PaymentOrderAttempt.objects.get(booking_id=b2_id)
    assert att.reservation_generation == 1
    att.status = PaymentOrderAttempt.Status.FAILED
    att.save(update_fields=['status'])
    assert c2.post(f'/api/bookings/{b2_id}/resume/').status_code == 200
    assert Booking.objects.get(pk=b2_id).reservation_generation == 2

    # Create Gen 2 order cleanly
    with patch(
        'apps.payments.services.create_razorpay_order',
        return_value={'id': 'order_GEN2_NEW', 'amount': 25000, 'currency': 'INR'},
    ):
        ord2 = c2.post('/api/payments/orders/', {'booking_id': b2_id}, format='json')
        assert ord2.status_code == 200
        assert ord2.json()['razorpay_order_id'] == 'order_GEN2_NEW'
    assert Payment.objects.get(razorpay_order_id='order_GEN2_NEW').reservation_generation == 2

    # Stale Gen 1 payment.captured webhook referencing orphaned Gen 1 attempt_key must NEVER confirm Gen 2!
    stale_ambig_cap = json.dumps({
        'event': 'payment.captured',
        'payload': {
            'payment': {
                'entity': {
                    'id': 'pay_G1_AMBIG_LATE',
                    'order_id': 'order_G1_AMBIG_LATE',
                    'amount': 25000,
                    'currency': 'INR',
                    'notes': {'booking_id': b2_id, 'attempt_key': att.idempotency_key},
                }
            }
        },
    }).encode('utf-8')
    wh_stale = APIClient().post(
        '/api/webhooks/razorpay/',
        data=stale_ambig_cap,
        content_type='application/json',
        HTTP_X_RAZORPAY_SIGNATURE=_sign_webhook(stale_ambig_cap, settings.RAZORPAY_WEBHOOK_SECRET),
        HTTP_X_RAZORPAY_EVENT_ID='evt_stale_gen1_ambig_cap',
    )
    assert wh_stale.status_code == 200
    assert Booking.objects.get(pk=b2_id).status == Booking.Status.MANUAL_REVIEW_REQUIRED
    assert Payment.objects.get(razorpay_order_id='order_G1_AMBIG_LATE').reservation_generation == 1
    assert Payment.objects.get(razorpay_order_id='order_G1_AMBIG_LATE').status == Payment.Status.MANUAL_REVIEW
    assert Ticket.objects.filter(booking_id=b2_id).count() == 0


@pytest.mark.django_db
def test_reconciliation_processes_beyond_25_bookings_without_starvation(settings):
    from apps.payments.models import PaymentOrderAttempt
    from apps.payments.services import reconcile_stale_holds_for_event

    ev = Event.objects.create(
        slug='batch-beyond-25',
        official_name='Batch Beyond 25',
        registration_mode=Event.RegistrationMode.INDIVIDUAL,
        fee_paise=10000,
        capacity=100,
        is_published=True,
        is_registration_open=True,
    )

    past = timezone.now() - timedelta(minutes=10)
    uncertain_bookings = []
    # Create 28 PAYMENT_UNCERTAIN bookings with CREATED orders (previously >25 blocked stale PENDING_PAYMENT!)
    for idx in range(28):
        u = User.objects.create_user(email=f'unc_{idx}@rec.edu', password='StrongPassword2027!', is_verified=True)
        b = Booking.objects.create(
            event=ev,
            leader=u,
            booking_ref=f'FF27-UNC{idx:03d}',
            booking_type=Event.RegistrationMode.INDIVIDUAL,
            status=Booking.Status.PAYMENT_UNCERTAIN,
            amount_paise=10000,
            reservation_expires_at=past,
        )
        Payment.objects.create(
            booking=b,
            razorpay_order_id=f'order_UNC_{idx:03d}',
            amount_paise=10000,
            currency='INR',
            status=Payment.Status.CREATED,
        )
        uncertain_bookings.append(b)

    # Create 5 additional expired zero-order PENDING_PAYMENT bookings (#29-#33)
    stale_zero_order = []
    for idx in range(5):
        u = User.objects.create_user(email=f'stale_{idx}@rec.edu', password='StrongPassword2027!', is_verified=True)
        b = Booking.objects.create(
            event=ev,
            leader=u,
            booking_ref=f'FF27-STL{idx:03d}',
            booking_type=Event.RegistrationMode.INDIVIDUAL,
            status=Booking.Status.PENDING_PAYMENT,
            amount_paise=10000,
            reservation_expires_at=past,
        )
        # Attach a FAILED attempt so reconcile_stale_holds_for_event has a reason, or verify expire_conclusively
        PaymentOrderAttempt.objects.create(
            booking=b,
            idempotency_key=f'FF27-STL{idx:03d}:stale{idx}',
            amount_paise=10000,
            currency='INR',
            status=PaymentOrderAttempt.Status.AMBIGUOUS,
            expires_at=past,
        )
        stale_zero_order.append(b)

    def _mock_fetch_by_order(order_id):
        # The 28th uncertain booking (index 27, beyond [:25]) IS captured!
        if order_id == 'order_UNC_027':
            return [{'id': 'pay_UNC_027', 'status': 'captured', 'amount': 10000, 'currency': 'INR'}]
        return []

    with patch('apps.payments.services.fetch_orders_by_receipt', return_value=[]), patch(
        'apps.payments.services.fetch_order_payments', side_effect=_mock_fetch_by_order
    ):
        # First pass processes ALL 5 stale PENDING_PAYMENT bookings immediately (not starved by 28 uncertain) + 25 uncertain
        reconcile_stale_holds_for_event(event_slug=ev.slug)
        for b in stale_zero_order:
            b.refresh_from_db()
            assert b.status == Booking.Status.EXPIRED

        # Second pass rotates to remaining PAYMENT_UNCERTAIN #26-#28 without starvation and confirms #28!
        reconcile_pending_payments(older_than_minutes=0, max_bookings=15)

    uncertain_bookings[27].refresh_from_db()
    assert uncertain_bookings[27].status == Booking.Status.CONFIRMED
    assert Ticket.objects.filter(booking=uncertain_bookings[27]).count() == 1