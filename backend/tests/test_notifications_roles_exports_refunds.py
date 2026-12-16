import hashlib
import hmac
from unittest.mock import patch

import pytest
from rest_framework.test import APIClient

from apps.accounts.models import OTPChallenge, User
from apps.audit.models import AuditLog
from apps.bookings.models import Booking
from apps.events.models import Event
from apps.notifications.models import EmailOutbox
from apps.notifications.services import _send_via_provider, flush_email_outbox
from apps.payments.models import Payment
from apps.tickets.models import Ticket


def _sign_checkout(order_id: str, payment_id: str, secret: str) -> str:
    return hmac.new(
        secret.encode('utf-8'),
        f'{order_id}|{payment_id}'.encode('utf-8'),
        hashlib.sha256,
    ).hexdigest()


@pytest.fixture
def roles_bundle(db):
    return {
        'participant': User.objects.create_user(
            email='student@rec.edu',
            password='StrongPassword2027!',
            full_name='=FORMULA_NAME',
            phone='9876543210',
            role=User.Role.PARTICIPANT,
            is_verified=True,
        ),
        'volunteer': User.objects.create_user(
            email='vol@filmclubrec.edu',
            password='StrongPassword2027!',
            full_name='Gate Vol',
            role=User.Role.VOLUNTEER,
            is_verified=True,
        ),
        'coordinator': User.objects.create_user(
            email='coord@filmclubrec.edu',
            password='StrongPassword2027!',
            full_name='Coord User',
            role=User.Role.EVENT_COORDINATOR,
            is_verified=True,
        ),
        'finance': User.objects.create_user(
            email='fin@filmclubrec.edu',
            password='StrongPassword2027!',
            full_name='Finance User',
            role=User.Role.FINANCE_ADMIN,
            is_verified=True,
        ),
        'tech': User.objects.create_user(
            email='tech@filmclubrec.edu',
            password='StrongPassword2027!',
            full_name='Tech Admin',
            role=User.Role.TECH_ADMIN,
            is_verified=True,
        ),
    }


@pytest.fixture
def sample_event(db):
    return Event.objects.create(
        slug='cine-quiz-phase5',
        official_name='CINE QUEST',
        short_name='Cine Quest',
        code='CQ27',
        category='Trivia',
        registration_mode=Event.RegistrationMode.TEAM,
        fee_paise=20000,
        capacity=20,
        min_team_size=1,
        max_team_size=3,
        is_published=True,
        is_registration_open=True,
    )


@pytest.mark.django_db(transaction=True)
def test_outbox_delivery_retry_flush_and_otp_redaction(settings, roles_bundle, sample_event):
    settings.RAZORPAY_KEY_ID = 'rzp_test_local_unit'
    settings.RAZORPAY_KEY_SECRET = 'test_secret_123456'
    sample_event.assigned_coordinators.add(roles_bundle['coordinator'])

    anon = APIClient()
    otp_resp = anon.post(
        '/api/auth/otp/send/',
        {'email': roles_bundle['participant'].email, 'purpose': OTPChallenge.Purpose.LOGIN_OTP},
        format='json',
    )
    assert otp_resp.status_code == 200
    otp_outbox = EmailOutbox.objects.filter(
        recipient_email=roles_bundle['participant'].email,
        template_key=OTPChallenge.Purpose.LOGIN_OTP,
    ).first()
    assert otp_outbox is not None
    assert otp_outbox.status == EmailOutbox.Status.SENT
    assert 'redacted' in otp_outbox.body_text.lower()

    # Confirmation email failure leaves FAILED outbox entry without blocking confirmation, then flush sends it
    p_cli = APIClient()
    p_cli.force_authenticate(user=roles_bundle['participant'])
    b_resp = p_cli.post(
        '/api/bookings/',
        {
            'event_slug': sample_event.slug,
            'team_name': '+MALICIOUS_TEAM',
            'members': [
                {
                    'full_name': '=MALICIOUS_NAME',
                    'email': roles_bundle['participant'].email,
                    'phone': '9876543210',
                    'college': 'REC',
                    'year_of_study': 'III Year',
                    'is_leader': True,
                }
            ],
        },
        format='json',
    )
    assert b_resp.status_code == 201
    booking_id = b_resp.json()['id']

    with patch('apps.payments.services.create_razorpay_order') as mock_create:
        mock_create.return_value = {'id': 'order_P5_1', 'amount': 20000, 'currency': 'INR'}
        p_cli.post('/api/payments/orders/', {'booking_id': booking_id}, format='json')

    sig = _sign_checkout('order_P5_1', 'pay_P5_1', settings.RAZORPAY_KEY_SECRET)
    with patch('apps.notifications.services._send_via_provider', side_effect=RuntimeError('SMTP timeout')):
        ver_resp = p_cli.post(
            '/api/payments/verify/',
            {
                'razorpay_order_id': 'order_P5_1',
                'razorpay_payment_id': 'pay_P5_1',
                'razorpay_signature': sig,
            },
            format='json',
        )
    assert ver_resp.status_code == 200
    assert Booking.objects.get(pk=booking_id).status == Booking.Status.CONFIRMED

    conf_email = EmailOutbox.objects.get(booking_id=booking_id, template_key='BOOKING_CONFIRMED')
    assert conf_email.status == EmailOutbox.Status.FAILED
    assert 'SMTP timeout' in conf_email.last_error

    # Retry flush via Tech Admin API succeeds when provider recovers
    tech_cli = APIClient()
    tech_cli.force_authenticate(user=roles_bundle['tech'])
    flush_resp = tech_cli.post('/api/admin/outbox/flush/', {}, format='json')
    assert flush_resp.status_code == 200
    assert flush_resp.json()['sent'] >= 1
    conf_email.refresh_from_db()
    assert conf_email.status == EmailOutbox.Status.SENT


@pytest.mark.django_db
def test_role_separation_refund_ticket_revocation_and_safe_csv(
    settings, roles_bundle, sample_event
):
    settings.RAZORPAY_KEY_ID = 'rzp_test_local_unit'
    settings.RAZORPAY_KEY_SECRET = 'test_secret_123456'
    sample_event.assigned_coordinators.add(roles_bundle['coordinator'])

    p_cli = APIClient()
    p_cli.force_authenticate(user=roles_bundle['participant'])
    b_resp = p_cli.post(
        '/api/bookings/',
        {
            'event_slug': sample_event.slug,
            'team_name': '=cmd|calc',
            'members': [
                {
                    'full_name': '+Malicious User',
                    'email': roles_bundle['participant'].email,
                    'phone': '9876543210',
                    'college': 'REC',
                    'year_of_study': 'III Year',
                    'is_leader': True,
                }
            ],
        },
        format='json',
    )
    booking_id = b_resp.json()['id']

    with patch('apps.payments.services.create_razorpay_order') as mock_create:
        mock_create.return_value = {'id': 'order_P5_REF', 'amount': 20000, 'currency': 'INR'}
        p_cli.post('/api/payments/orders/', {'booking_id': booking_id}, format='json')

    sig = _sign_checkout('order_P5_REF', 'pay_P5_REF', settings.RAZORPAY_KEY_SECRET)
    p_cli.post(
        '/api/payments/verify/',
        {
            'razorpay_order_id': 'order_P5_REF',
            'razorpay_payment_id': 'pay_P5_REF',
            'razorpay_signature': sig,
        },
        format='json',
    )

    # Volunteer is blocked from Admin bookings, finance, and refunds
    vol_cli = APIClient()
    vol_cli.force_authenticate(user=roles_bundle['volunteer'])
    assert vol_cli.get('/api/admin/bookings/').status_code == 403
    assert vol_cli.get('/api/admin/finance/summary/').status_code == 403

    # Event Coordinator can view bookings & export sanitized CSV, but CANNOT refund or edit roles
    coord_cli = APIClient()
    coord_cli.force_authenticate(user=roles_bundle['coordinator'])
    assert coord_cli.get('/api/admin/bookings/').status_code == 200
    assert (
        coord_cli.post(
            f'/api/admin/bookings/{booking_id}/refund/',
            {'reason': 'Coordinator attempt'},
            format='json',
        ).status_code
        == 403
    )
    assert (
        coord_cli.patch(
            f'/api/admin/users/{roles_bundle["volunteer"].id}/role/',
            {'role': User.Role.SUPER_ADMIN},
            format='json',
        ).status_code
        == 403
    )

    csv_resp = coord_cli.get('/api/admin/bookings/export.csv')
    assert csv_resp.status_code == 200
    csv_body = csv_resp.content.decode('utf-8')
    assert "'=cmd|calc" in csv_body
    assert "'+Malicious User" in csv_body

    # Finance Admin cannot create events or change roles, CAN inspect finance & process Razorpay refund
    fin_cli = APIClient()
    fin_cli.force_authenticate(user=roles_bundle['finance'])
    assert (
        fin_cli.post('/api/admin/events/', {'official_name': 'HACK'}, format='json').status_code
        == 403
    )
    fin_summary = fin_cli.get('/api/admin/finance/summary/')
    assert fin_summary.status_code == 200
    assert fin_summary.json()['total_revenue_rupees'] == 200

    with patch('apps.payments.services.create_razorpay_refund') as mock_refund:
        mock_refund.return_value = {'id': 'rfnd_LOCAL_1', 'status': 'processed'}
        refund_resp = fin_cli.post(
            f'/api/admin/bookings/{booking_id}/refund/',
            {'reason': 'Schedule conflict requested by team'},
            format='json',
        )
    assert refund_resp.status_code == 200
    assert refund_resp.json()['booking']['status'] == Booking.Status.REFUNDED
    assert Payment.objects.get(razorpay_order_id='order_P5_REF').status == Payment.Status.REFUNDED
    assert Ticket.objects.get(booking_id=booking_id).status == Ticket.Status.REVOKED
    assert AuditLog.objects.filter(action='BOOKING_REFUNDED', target_id=booking_id).exists()
    assert EmailOutbox.objects.filter(booking_id=booking_id, template_key='BOOKING_REFUNDED').exists()

    # Tech Admin can promote/update roles and cannot self-demote
    tech_cli = APIClient()
    tech_cli.force_authenticate(user=roles_bundle['tech'])
    role_ok = tech_cli.patch(
        f'/api/admin/users/{roles_bundle["participant"].id}/role/',
        {'role': User.Role.VOLUNTEER, 'reason': 'Assigned to gate 2'},
        format='json',
    )
    assert role_ok.status_code == 200
    assert role_ok.json()['role'] == User.Role.VOLUNTEER
    assert AuditLog.objects.filter(action='USER_ROLE_UPDATED', target_id=str(roles_bundle['participant'].id)).exists()

    self_demote = tech_cli.patch(
        f'/api/admin/users/{roles_bundle["tech"].id}/role/',
        {'role': User.Role.PARTICIPANT},
        format='json',
    )
    assert self_demote.status_code == 400


def test_brevo_provider_payload_validation_and_delivery(settings):
    settings.EMAIL_PROVIDER = 'brevo'
    settings.EMAIL_PROVIDER_API_KEY = 'replace_with_api_key'
    settings.DEFAULT_FROM_EMAIL = 'noreply@example.com'

    with pytest.raises(RuntimeError, match='EMAIL_PROVIDER_API_KEY is not configured for Brevo'):
        _send_via_provider(recipient_email='user@rec.edu', subject='Hi', body_text='Body')

    settings.EMAIL_PROVIDER_API_KEY = 'xkeysib-test-unit-only'
    with pytest.raises(RuntimeError, match='verified Brevo sender'):
        _send_via_provider(recipient_email='user@rec.edu', subject='Hi', body_text='Body')

    settings.DEFAULT_FROM_EMAIL = 'Film Club REC <fest@filmclubrec.edu>'
    with patch('apps.notifications.services._post_json') as mock_post:
        mock_post.return_value = {'messageId': '<2027.brevo@smtp-relay>'}
        msg_id = _send_via_provider(
            recipient_email='student@rec.edu',
            subject='FILM FEST 2027 OTP',
            body_text='Your code is 123456',
        )

    assert msg_id == '<2027.brevo@smtp-relay>'
    call_kwargs = mock_post.call_args.kwargs
    assert call_kwargs['url'] == 'https://api.brevo.com/v3/smtp/email'
    assert call_kwargs['headers']['api-key'] == 'xkeysib-test-unit-only'
    assert call_kwargs['payload']['sender'] == {
        'name': 'Film Club REC',
        'email': 'fest@filmclubrec.edu',
    }
    assert call_kwargs['payload']['to'] == [{'email': 'student@rec.edu'}]


def test_email_allowed_recipients_blocks_unlisted_preview_addresses(settings):
    settings.EMAIL_PROVIDER = 'brevo'
    settings.EMAIL_PROVIDER_API_KEY = 'xkeysib-test-unit-only'
    settings.DEFAULT_FROM_EMAIL = 'REC Film Fest 2027 <fest@filmclubrec.edu>'
    settings.EMAIL_ALLOWED_RECIPIENTS = ['tester@rajalakshmi.edu.in', '@preview.example.com']

    with patch('apps.notifications.services._post_json') as mock_post:
        with pytest.raises(RuntimeError, match='EMAIL_ALLOWED_RECIPIENTS'):
            _send_via_provider(
                recipient_email='real.participant@gmail.com',
                subject='Test',
                body_text='Body',
            )
        mock_post.assert_not_called()

        mock_post.return_value = {'messageId': '<preview.ok@brevo>'}
        msg_id = _send_via_provider(
            recipient_email='tester@rajalakshmi.edu.in',
            subject='Test',
            body_text='Body',
        )
        assert msg_id == '<preview.ok@brevo>'

        msg_id_domain = _send_via_provider(
            recipient_email='qa@preview.example.com',
            subject='Test',
            body_text='Body',
        )
        assert msg_id_domain == '<preview.ok@brevo>'