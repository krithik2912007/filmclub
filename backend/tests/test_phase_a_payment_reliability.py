import hashlib
import hmac
import http.client
import io
import json
import logging
import socket
import time
import urllib.error
from unittest.mock import patch

import pytest
from django.contrib import admin
from django.db import DatabaseError
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.bookings.models import Booking
from apps.events.models import Event
from apps.notifications.models import EmailOutbox
from apps.notifications.services import flush_email_outbox
from apps.payments.gateway import GatewayRequestError, fetch_orders_by_receipt
from apps.payments.models import FinancialEvent, Payment, PaymentOrderAttempt, WebhookEvent
from apps.tickets.models import Ticket


def _sign_webhook(raw_body: bytes, secret: str) -> str:
    return hmac.new(secret.encode('utf-8'), raw_body, hashlib.sha256).hexdigest()


class _FakeHTTPResponse:
    def __init__(self, body: bytes):
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        return False


@pytest.fixture
def phase_a_event(db):
    return Event.objects.create(
        slug='phase-a-cinema',
        official_name='PHASE A CINEMA',
        short_name='Phase A',
        category='Screening',
        registration_mode=Event.RegistrationMode.TEAM,
        fee_paise=30000,
        capacity=10,
        min_team_size=1,
        max_team_size=4,
        is_published=True,
        is_registration_open=True,
    )


def _make_leader_booking(email: str, event_slug: str) -> tuple[User, APIClient, dict]:
    user = User.objects.create_user(
        email=email,
        password='StrongPassword2027!',
        full_name='Delegate Leader',
        phone='9876543210',
        is_verified=True,
    )
    cli = APIClient()
    cli.force_authenticate(user=user)
    resp = cli.post(
        '/api/bookings/',
        {
            'event_slug': event_slug,
            'team_name': f'Team {email}',
            'members': [
                {
                    'full_name': 'Delegate Leader',
                    'email': email,
                    'phone': '9876543210',
                    'college': 'REC',
                    'year_of_study': 'III Year',
                    'is_leader': True,
                }
            ],
        },
        format='json',
    )
    assert resp.status_code == 201, resp.content
    return user, cli, resp.json()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ('side_effect_factory', 'expected_classification_prefix'),
    [
        (lambda: urllib.error.URLError(TimeoutError('connect timed out')), 'TIMEOUT'),
        (lambda: TimeoutError('read timed out'), 'TIMEOUT'),
        (lambda: socket.timeout('socket timed out'), 'TIMEOUT'),
        (lambda: http.client.RemoteDisconnected('Remote end closed connection without response'), 'HTTP_PROTOCOL_ERROR'),
        (lambda: ConnectionResetError(104, 'Connection reset by peer'), 'SOCKET_TRANSPORT_ERROR'),
        (lambda: _FakeHTTPResponse(b'{"id": "order_TRUNCATED'), 'MALFORMED_RESPONSE'),
        (lambda: _FakeHTTPResponse(b'["unexpected-list"]'), 'MALFORMED_RESPONSE'),
    ],
)
def test_gateway_transport_and_malformed_failures_classify_as_ambiguous_and_recover(
    settings,
    phase_a_event,
    caplog,
    side_effect_factory,
    expected_classification_prefix,
):
    """
    Timeout, socket timeout, HTTP protocol error, connection reset, URLError, and malformed/truncated JSON
    must mark PaymentOrderAttempt AMBIGUOUS (never FAILED), never leak secrets in logs, and recover via receipt.
    """
    settings.RAZORPAY_KEY_ID = 'rzp_test_phase_a_secret_key'
    settings.RAZORPAY_KEY_SECRET = 'rzp_secret_must_never_leak_999'

    _, cli, booking = _make_leader_booking(
        f'amb_{expected_classification_prefix.lower()}_{id(side_effect_factory)}@rec.edu',
        phase_a_event.slug,
    )

    caplog.set_level(logging.WARNING, logger='filmfest')
    outcome = side_effect_factory()

    def _urlopen_stub(req, timeout=15):
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    with patch('apps.payments.gateway.urllib.request.urlopen', side_effect=_urlopen_stub):
        err_resp = cli.post('/api/payments/orders/', {'booking_id': booking['id']}, format='json')

    assert err_resp.status_code == 502
    attempt = PaymentOrderAttempt.objects.get(booking_id=booking['id'])
    assert attempt.status == PaymentOrderAttempt.Status.AMBIGUOUS
    assert attempt.last_error_classification.startswith(expected_classification_prefix)
    assert attempt.recovery_attempts == 0

    # Ensure logs never expose credentials or Basic auth tokens
    joined_logs = '\n'.join(rec.getMessage() for rec in caplog.records)
    assert 'rzp_test_phase_a_secret_key' not in joined_logs
    assert 'rzp_secret_must_never_leak_999' not in joined_logs
    assert 'Basic ' not in joined_logs

    # Next order attempt recovers via receipt without calling create_razorpay_order again!
    recovered_id = f'order_REC_{attempt.id.hex[:10]}'
    with patch(
        'apps.payments.services.fetch_orders_by_receipt',
        return_value=[{'id': recovered_id, 'amount': 30000, 'currency': 'INR'}],
    ) as mock_receipt, patch(
        'apps.payments.services.create_razorpay_order',
        side_effect=AssertionError('Must reconcile receipt first and never create a duplicate order!'),
    ):
        ok_resp = cli.post('/api/payments/orders/', {'booking_id': booking['id']}, format='json')

    assert ok_resp.status_code == 200
    assert ok_resp.json()['razorpay_order_id'] == recovered_id
    assert mock_receipt.call_count == 1
    attempt.refresh_from_db()
    assert attempt.status == PaymentOrderAttempt.Status.SUCCEEDED
    assert attempt.razorpay_order_id == recovered_id
    assert attempt.recovery_attempts == 1
    assert attempt.last_recovery_at is not None


@pytest.mark.django_db(transaction=True)
def test_http_429_no_blind_order_retry_and_bounded_get_backoff(settings, phase_a_event):
    """
    HTTP 429 on POST /orders must NOT retry blindly or create duplicate orders; it classifies AMBIGUOUS
    so receipt recovery runs next. Idempotent GET 429 honors small Retry-After and stops if Retry-After > budget.
    """
    settings.RAZORPAY_KEY_ID = 'rzp_test_429_unit'
    settings.RAZORPAY_KEY_SECRET = 'secret_429_unit'

    _, cli, booking = _make_leader_booking('http429@rec.edu', phase_a_event.slug)

    http_429 = urllib.error.HTTPError(
        url='https://api.razorpay.com/v1/orders',
        code=429,
        msg='Too Many Requests',
        hdrs={'Retry-After': '0.1'},
        fp=io.BytesIO(b'{"error":{"description":"rate limit exceeded"}}'),
    )
    post_calls = 0

    def _mock_post_429(req, timeout=15):
        nonlocal post_calls
        post_calls += 1
        raise http_429

    with patch('apps.payments.gateway.urllib.request.urlopen', side_effect=_mock_post_429):
        resp = cli.post('/api/payments/orders/', {'booking_id': booking['id']}, format='json')

    assert resp.status_code == 502
    assert post_calls == 1
    attempt = PaymentOrderAttempt.objects.get(booking_id=booking['id'])
    assert attempt.status == PaymentOrderAttempt.Status.AMBIGUOUS
    assert attempt.last_error_classification == 'HTTP_429_RATE_LIMITED'

    # Idempotent GET honors small Retry-After once and succeeds
    get_calls = 0

    def _mock_get_429_then_ok(req, timeout=15):
        nonlocal get_calls
        get_calls += 1
        if get_calls == 1:
            raise urllib.error.HTTPError(
                url=req.full_url,
                code=429,
                msg='Too Many Requests',
                hdrs={'Retry-After': '0.02'},
                fp=io.BytesIO(b'{}'),
            )
        return _FakeHTTPResponse(json.dumps({'items': [{'id': 'order_AFTER_429'}]}).encode('utf-8'))

    with patch('apps.payments.gateway.urllib.request.urlopen', side_effect=_mock_get_429_then_ok):
        items = fetch_orders_by_receipt('FF27-TEST:rcpt1')
    assert get_calls == 2
    assert items == [{'id': 'order_AFTER_429'}]

    # Huge Retry-After (60s > retry budget) must abort immediately without sleeping 60s
    t0 = time.monotonic()
    with patch(
        'apps.payments.gateway.urllib.request.urlopen',
        side_effect=urllib.error.HTTPError(
            url='https://api.razorpay.com/v1/orders?receipt=x',
            code=429,
            msg='Too Many Requests',
            hdrs={'Retry-After': '60'},
            fp=io.BytesIO(b'{}'),
        ),
    ):
        with pytest.raises(GatewayRequestError) as exc_info:
            fetch_orders_by_receipt('FF27-TEST:rcpt2')
    elapsed = time.monotonic() - t0
    assert elapsed < 1.0
    assert exc_info.value.classification == 'HTTP_429_RATE_LIMITED'
    assert exc_info.value.status_code == 429


@pytest.mark.django_db(transaction=True)
def test_webhook_does_not_wait_for_slow_email_provider_and_queues_durably(settings, phase_a_event):
    """
    Even with EMAIL_ASYNC_DISPATCH_ONLY=False and EMAIL_PROVIDER='brevo', webhook processing must NOT
    invoke Brevo synchronously; it commits WebhookEvent, Payment, Booking, Ticket, and EmailOutbox together,
    remains idempotent on replay, and rolls back cleanly if DB persistence fails.
    """
    settings.RAZORPAY_KEY_ID = 'rzp_test_wh_async'
    settings.RAZORPAY_KEY_SECRET = 'wh_async_key_secret'
    settings.RAZORPAY_WEBHOOK_SECRET = 'whsec_async_test_123'
    settings.EMAIL_PROVIDER = 'brevo'
    settings.EMAIL_PROVIDER_API_KEY = 'xkeysib-test-only'
    settings.EMAIL_ASYNC_DISPATCH_ONLY = False

    _, cli, booking = _make_leader_booking('slowemail@rec.edu', phase_a_event.slug)
    with patch(
        'apps.payments.services.create_razorpay_order',
        return_value={'id': 'order_WH_ASYNC_1', 'amount': 30000, 'currency': 'INR'},
    ):
        ord_res = cli.post('/api/payments/orders/', {'booking_id': booking['id']}, format='json')
    assert ord_res.status_code == 200

    wh_body = json.dumps(
        {
            'event': 'payment.captured',
            'payload': {
                'payment': {
                    'entity': {
                        'id': 'pay_WH_ASYNC_1',
                        'order_id': 'order_WH_ASYNC_1',
                        'amount': 30000,
                        'currency': 'INR',
                        'method': 'upi',
                        'notes': {'booking_id': booking['id'], 'booking_ref': booking['booking_ref']},
                    }
                }
            },
        }
    ).encode('utf-8')
    sig = _sign_webhook(wh_body, settings.RAZORPAY_WEBHOOK_SECRET)

    def _slow_brevo(**kwargs):
        time.sleep(2.5)
        return {'messageId': '<slow-msg-1>'}

    with patch('apps.notifications.services._post_json', side_effect=_slow_brevo) as mock_brevo:
        t0 = time.monotonic()
        wh_res = APIClient().post(
            '/api/webhooks/razorpay/',
            data=wh_body,
            content_type='application/json',
            HTTP_X_RAZORPAY_SIGNATURE=sig,
            HTTP_X_RAZORPAY_EVENT_ID='evt_slow_email_1',
        )
        elapsed = time.monotonic() - t0

    assert wh_res.status_code == 200
    assert mock_brevo.call_count == 0
    assert elapsed < 1.0

    b_obj = Booking.objects.get(pk=booking['id'])
    assert b_obj.status == Booking.Status.CONFIRMED
    assert Ticket.objects.filter(booking=b_obj).count() == 1
    outbox = EmailOutbox.objects.get(booking=b_obj, template_key='BOOKING_CONFIRMED')
    assert outbox.status == EmailOutbox.Status.PENDING
    assert WebhookEvent.objects.get(event_id='evt_slow_email_1').processed is True

    # Replay same webhook -> duplicate, still 1 Ticket and 1 EmailOutbox row
    replay_res = APIClient().post(
        '/api/webhooks/razorpay/',
        data=wh_body,
        content_type='application/json',
        HTTP_X_RAZORPAY_SIGNATURE=sig,
        HTTP_X_RAZORPAY_EVENT_ID='evt_slow_email_1',
    )
    assert replay_res.status_code == 200
    assert replay_res.json()['status'] == 'duplicate'
    assert Ticket.objects.filter(booking=b_obj).count() == 1
    assert EmailOutbox.objects.filter(booking=b_obj).count() == 1

    # Separate outbox flush delivers the confirmation email cleanly
    with patch('apps.notifications.services._post_json', return_value={'messageId': '<ok-flush-1>'}):
        flush_stats = flush_email_outbox(max_items=20, ignore_backoff=True)
    assert flush_stats['sent'] == 1
    outbox.refresh_from_db()
    assert outbox.status == EmailOutbox.Status.SENT

    # If DB persistence fails mid-webhook, nothing commits and webhook does not return 200 OK
    _, cli2, b2 = _make_leader_booking('dbfail@rec.edu', phase_a_event.slug)
    with patch(
        'apps.payments.services.create_razorpay_order',
        return_value={'id': 'order_DB_FAIL_1', 'amount': 30000, 'currency': 'INR'},
    ):
        cli2.post('/api/payments/orders/', {'booking_id': b2['id']}, format='json')
    wh_fail_body = json.dumps(
        {
            'event': 'payment.captured',
            'payload': {
                'payment': {
                    'entity': {
                        'id': 'pay_DB_FAIL_1',
                        'order_id': 'order_DB_FAIL_1',
                        'amount': 30000,
                        'currency': 'INR',
                    }
                }
            },
        }
    ).encode('utf-8')
    fail_sig = _sign_webhook(wh_fail_body, settings.RAZORPAY_WEBHOOK_SECRET)
    with patch('apps.payments.services.enqueue_booking_confirmation_email', side_effect=DatabaseError('disk full')):
        with pytest.raises(DatabaseError):
            APIClient().post(
                '/api/webhooks/razorpay/',
                data=wh_fail_body,
                content_type='application/json',
                HTTP_X_RAZORPAY_SIGNATURE=fail_sig,
                HTTP_X_RAZORPAY_EVENT_ID='evt_db_fail_rollback',
            )
    assert WebhookEvent.objects.filter(event_id='evt_db_fail_rollback').count() == 0
    assert Booking.objects.get(pk=b2['id']).status == Booking.Status.PENDING_PAYMENT
    assert Ticket.objects.filter(booking_id=b2['id']).count() == 0
    assert EmailOutbox.objects.filter(booking_id=b2['id']).count() == 0


@pytest.mark.django_db(transaction=True)
def test_gateway_refund_and_dispute_events_are_auditable_and_preserve_captured_state(settings, phase_a_event):
    """
    Gateway-initiated refund.* and payment.dispute.* webhooks (both linked by payment_id and unresolved)
    create idempotent FinancialEvent + AuditLog entries without initiating refunds or mutating CAPTURED/CONFIRMED state.
    """
    settings.RAZORPAY_KEY_ID = 'rzp_test_fin_audit'
    settings.RAZORPAY_KEY_SECRET = 'fin_audit_secret'
    settings.RAZORPAY_WEBHOOK_SECRET = 'whsec_fin_audit_123'

    _, cli, booking = _make_leader_booking('fin_audit@rec.edu', phase_a_event.slug)
    with patch(
        'apps.payments.services.create_razorpay_order',
        return_value={'id': 'order_FIN_1', 'amount': 30000, 'currency': 'INR'},
    ):
        cli.post('/api/payments/orders/', {'booking_id': booking['id']}, format='json')

    cap_body = json.dumps(
        {
            'event': 'payment.captured',
            'payload': {
                'payment': {
                    'entity': {
                        'id': 'pay_FIN_1',
                        'order_id': 'order_FIN_1',
                        'amount': 30000,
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
            data=cap_body,
            content_type='application/json',
            HTTP_X_RAZORPAY_SIGNATURE=_sign_webhook(cap_body, settings.RAZORPAY_WEBHOOK_SECRET),
            HTTP_X_RAZORPAY_EVENT_ID='evt_fin_cap_1',
        )
        .status_code
        == 200
    )

    # Incoming gateway auto-refund webhook containing payment_id only (no order_id)
    refund_body = json.dumps(
        {
            'event': 'refund.processed',
            'payload': {
                'refund': {
                    'entity': {
                        'id': 'rfnd_AUTO_1',
                        'payment_id': 'pay_FIN_1',
                        'amount': 30000,
                        'currency': 'INR',
                        'status': 'processed',
                        'speed_processed': 'normal',
                    }
                }
            },
        }
    ).encode('utf-8')
    refund_sig = _sign_webhook(refund_body, settings.RAZORPAY_WEBHOOK_SECRET)
    ref_res = APIClient().post(
        '/api/webhooks/razorpay/',
        data=refund_body,
        content_type='application/json',
        HTTP_X_RAZORPAY_SIGNATURE=refund_sig,
        HTTP_X_RAZORPAY_EVENT_ID='evt_refund_linked_1',
    )
    assert ref_res.status_code == 200
    assert ref_res.json()['resolution_status'] == FinancialEvent.ResolutionStatus.LINKED

    # Duplicate refund webhook does not duplicate FinancialEvent or AuditLog
    dup_ref_res = APIClient().post(
        '/api/webhooks/razorpay/',
        data=refund_body,
        content_type='application/json',
        HTTP_X_RAZORPAY_SIGNATURE=refund_sig,
        HTTP_X_RAZORPAY_EVENT_ID='evt_refund_linked_1',
    )
    assert dup_ref_res.status_code == 200
    assert dup_ref_res.json()['status'] == 'duplicate'
    assert FinancialEvent.objects.filter(external_event_id='evt_refund_linked_1').count() == 1
    assert AuditLog.objects.filter(action='GATEWAY_REFUND_EVENT', target_id=booking['id']).count() == 1

    # Payment stays CAPTURED and Booking stays CONFIRMED (no refund/cancellation state)
    pay_obj = Payment.objects.get(razorpay_order_id='order_FIN_1')
    b_obj = Booking.objects.get(pk=booking['id'])
    assert pay_obj.status == Payment.Status.CAPTURED
    assert b_obj.status == Booking.Status.CONFIRMED

    # Unknown dispute webhook becomes an Admin-visible UNRESOLVED FinancialEvent
    dispute_body = json.dumps(
        {
            'event': 'payment.dispute.created',
            'payload': {
                'dispute': {
                    'entity': {
                        'id': 'disp_UNKNOWN_99',
                        'payment_id': 'pay_UNKNOWN_99',
                        'amount': 30000,
                        'currency': 'INR',
                        'status': 'open',
                        'phase': 'chargeback',
                        'reason_code': 'goods_or_services_not_provided',
                    }
                }
            },
        }
    ).encode('utf-8')
    disp_res = APIClient().post(
        '/api/webhooks/razorpay/',
        data=dispute_body,
        content_type='application/json',
        HTTP_X_RAZORPAY_SIGNATURE=_sign_webhook(dispute_body, settings.RAZORPAY_WEBHOOK_SECRET),
        HTTP_X_RAZORPAY_EVENT_ID='evt_dispute_unknown_1',
    )
    assert disp_res.status_code == 200
    assert disp_res.json()['resolution_status'] == FinancialEvent.ResolutionStatus.UNRESOLVED

    unresolved = FinancialEvent.objects.get(external_event_id='evt_dispute_unknown_1')
    assert unresolved.payment is None
    assert unresolved.booking is None
    assert unresolved.gateway_entity_id == 'disp_UNKNOWN_99'
    assert AuditLog.objects.filter(action='GATEWAY_DISPUTE_EVENT_UNRESOLVED', target_id='evt_dispute_unknown_1').exists()


@pytest.mark.django_db
def test_payment_order_attempt_and_financial_event_admin_visibility_rbac(phase_a_event):
    """
    PaymentOrderAttempt and FinancialEvent are registered in Django Admin and exposed only to
    FINANCE_ADMIN, TECH_ADMIN, and SUPER_ADMIN without exposing participant PII or secrets.
    """
    assert PaymentOrderAttempt in admin.site._registry
    assert FinancialEvent in admin.site._registry

    leader, leader_cli, booking = _make_leader_booking('rbac_leader@rec.edu', phase_a_event.slug)
    volunteer = User.objects.create_user(
        email='vol_rbac@rec.edu',
        password='StrongPassword2027!',
        role=User.Role.VOLUNTEER,
        is_verified=True,
    )
    coordinator = User.objects.create_user(
        email='coord_rbac@rec.edu',
        password='StrongPassword2027!',
        role=User.Role.EVENT_COORDINATOR,
        is_verified=True,
    )
    phase_a_event.assigned_coordinators.add(coordinator)
    finance = User.objects.create_user(
        email='fin_rbac@rec.edu',
        password='StrongPassword2027!',
        role=User.Role.FINANCE_ADMIN,
        is_verified=True,
    )
    tech = User.objects.create_user(
        email='tech_rbac@rec.edu',
        password='StrongPassword2027!',
        role=User.Role.TECH_ADMIN,
        is_verified=True,
    )
    super_admin = User.objects.create_user(
        email='super_rbac@rec.edu',
        password='StrongPassword2027!',
        role=User.Role.SUPER_ADMIN,
        is_verified=True,
    )

    from django.utils import timezone

    PaymentOrderAttempt.objects.create(
        booking_id=booking['id'],
        idempotency_key=f"{booking['booking_ref']}:rbac001",
        amount_paise=30000,
        currency='INR',
        status=PaymentOrderAttempt.Status.AMBIGUOUS,
        reservation_generation=2,
        razorpay_order_id='',
        recovery_attempts=1,
        last_error_classification='TIMEOUT',
        error_message='Read timeout cleanly classified.',
        expires_at=timezone.now(),
    )
    FinancialEvent.objects.create(
        event_type='refund.created',
        external_event_id='evt_rbac_fin_1',
        gateway_entity_id='rfnd_rbac_1',
        razorpay_payment_id='pay_rbac_missing',
        amount_paise=30000,
        currency='INR',
        resolution_status=FinancialEvent.ResolutionStatus.UNRESOLVED,
        summary='Unresolved refund notice for finance audit.',
    )

    # Unauthenticated and unauthorized roles are blocked
    anon = APIClient()
    assert anon.get('/api/admin/payments/order-attempts/').status_code in {401, 403}
    assert anon.get('/api/admin/payments/financial-events/').status_code in {401, 403}

    for unauthorized_user in (leader, volunteer, coordinator):
        u_cli = APIClient()
        u_cli.force_authenticate(user=unauthorized_user)
        assert u_cli.get('/api/admin/payments/order-attempts/').status_code == 403
        assert u_cli.get('/api/admin/payments/financial-events/').status_code == 403

    # Authorized admin roles can inspect safe diagnostic fields without PII
    for authorized_user in (finance, tech, super_admin):
        a_cli = APIClient()
        a_cli.force_authenticate(user=authorized_user)

        att_res = a_cli.get('/api/admin/payments/order-attempts/?status=AMBIGUOUS')
        assert att_res.status_code == 200
        att_data = att_res.json()
        assert att_data['count'] >= 1
        row = att_data['results'][0]
        assert row['booking_ref'] == booking['booking_ref']
        assert row['reservation_generation'] == 2
        assert row['idempotency_key'] == f"{booking['booking_ref']}:rbac001"
        assert row['status'] == PaymentOrderAttempt.Status.AMBIGUOUS
        assert row['recovery_attempts'] == 1
        assert row['last_error_classification'] == 'TIMEOUT'
        assert 'created_at' in row and 'updated_at' in row
        serialized_att = json.dumps(row)
        assert 'rbac_leader@rec.edu' not in serialized_att
        assert '9876543210' not in serialized_att

        fin_res = a_cli.get('/api/admin/payments/financial-events/?resolution_status=UNRESOLVED')
        assert fin_res.status_code == 200
        fin_data = fin_res.json()
        assert fin_data['count'] >= 1
        fin_row = fin_data['results'][0]
        assert fin_row['external_event_id'] == 'evt_rbac_fin_1'
        assert fin_row['resolution_status'] == FinancialEvent.ResolutionStatus.UNRESOLVED
