import hashlib
import hmac
from unittest.mock import patch

import pytest
from django.core import mail
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.bookings.models import Booking
from apps.events.models import Event
from apps.notifications.models import EmailOutbox
from apps.tickets.models import CheckInLog, Ticket


def _sign_checkout(order_id: str, payment_id: str, secret: str) -> str:
    return hmac.new(
        secret.encode('utf-8'),
        f'{order_id}|{payment_id}'.encode('utf-8'),
        hashlib.sha256,
    ).hexdigest()


@pytest.mark.django_db(transaction=True)
def test_complete_participant_and_volunteer_end_to_end_journey(settings):
    """
    Full E2E backend journey matching UI actions:
    Signup -> OTP Verify -> Logout -> Login -> Individual Booking -> Team Booking
    -> Razorpay Order -> Verify Signature -> Brevo Confirmation -> QR Ticket
    -> Volunteer Login -> QR Lookup -> Admit -> Duplicate Reject -> Dashboard Update.
    """
    settings.RAZORPAY_KEY_ID = 'rzp_test_local_unit'
    settings.RAZORPAY_KEY_SECRET = 'test_secret_123456'

    ind_event = Event.objects.create(
        slug='maaruvedam-e2e',
        official_name='MAARUVEDAM',
        short_name='Maaruvedam',
        code='MV',
        category='Mono-Acting',
        registration_mode=Event.RegistrationMode.INDIVIDUAL,
        fee_paise=10000,
        capacity=30,
        is_published=True,
        is_registration_open=True,
    )
    team_event = Event.objects.create(
        slug='60-second-cinema-e2e',
        official_name='60 SECOND CINEMA',
        short_name='60 Sec',
        code='60',
        category='Micro-Short',
        registration_mode=Event.RegistrationMode.TEAM,
        fee_paise=20000,
        capacity=20,
        min_team_size=2,
        max_team_size=4,
        requires_submission_link=True,
        is_published=True,
        is_registration_open=True,
    )
    volunteer = User.objects.create_user(
        email='e2e.volunteer@filmclubrec.edu',
        password='VolunteerStrongPass!27',
        full_name='Gate Volunteer',
        phone='9876500010',
        role=User.Role.VOLUNTEER,
        is_verified=True,
    )

    p_cli = APIClient(enforce_csrf_checks=True)

    # 1. CSRF + Signup + Email OTP Verification
    csrf_res = p_cli.get('/api/auth/csrf/')
    assert csrf_res.status_code == 200
    csrf_token = csrf_res.json()['csrfToken']

    signup_res = p_cli.post(
        '/api/auth/signup/',
        {
            'full_name': 'Karthikeya R',
            'email': 'e2e.participant@rec.edu',
            'phone': '9876511111',
            'password': 'ParticipantPass!27',
        },
        format='json',
        HTTP_X_CSRFTOKEN=csrf_token,
    )
    assert signup_res.status_code == 201
    otp_code = [w for w in mail.outbox[-1].body.split() if w.isdigit() and len(w) == 6][0]

    verify_otp_res = p_cli.post(
        '/api/auth/otp/verify/',
        {'email': 'e2e.participant@rec.edu', 'code': otp_code, 'purpose': 'SIGNUP_VERIFY'},
        format='json',
        HTTP_X_CSRFTOKEN=csrf_token,
    )
    assert verify_otp_res.status_code == 200
    assert verify_otp_res.json()['authenticated'] is True

    # 2. Logout -> Login
    logout_res = p_cli.post('/api/auth/logout/', {}, format='json', HTTP_X_CSRFTOKEN=p_cli.cookies['csrftoken'].value)
    assert logout_res.status_code == 200
    assert p_cli.get('/api/auth/me/').json()['authenticated'] is False

    csrf_token_2 = p_cli.get('/api/auth/csrf/').json()['csrfToken']
    login_res = p_cli.post(
        '/api/auth/login/',
        {'email': 'e2e.participant@rec.edu', 'password': 'ParticipantPass!27'},
        format='json',
        HTTP_X_CSRFTOKEN=csrf_token_2,
    )
    assert login_res.status_code == 200
    assert login_res.json()['user']['is_verified'] is True

    # Refresh CSRF token after login rotation
    csrf_token_3 = p_cli.get('/api/auth/csrf/').json()['csrfToken']

    # 3. Individual Event Registration
    ind_book = p_cli.post(
        '/api/bookings/',
        {
            'event_slug': ind_event.slug,
            'members': [
                {
                    'full_name': 'Karthikeya R',
                    'email': 'e2e.participant@rec.edu',
                    'phone': '9876511111',
                    'college': 'REC',
                    'year_of_study': 'III Year',
                    'is_leader': True,
                }
            ],
        },
        format='json',
        HTTP_X_CSRFTOKEN=csrf_token_3,
    )
    assert ind_book.status_code == 201
    ind_booking_id = ind_book.json()['id']

    # 4. Team Event Registration with Multiple Members
    team_book = p_cli.post(
        '/api/bookings/',
        {
            'event_slug': team_event.slug,
            'team_name': 'Lenscrafters REC',
            'submission_link': 'https://youtu.be/test-e2e-cut',
            'members': [
                {
                    'full_name': 'Karthikeya R',
                    'email': 'e2e.participant@rec.edu',
                    'phone': '9876511111',
                    'college': 'REC',
                    'year_of_study': 'III Year',
                    'is_leader': True,
                },
                {
                    'full_name': 'Ananya Editor',
                    'email': 'ananya.e2e@rec.edu',
                    'phone': '9876522222',
                    'college': 'REC',
                    'year_of_study': 'II Year',
                    'is_leader': False,
                },
                {
                    'full_name': 'Vikram Sound',
                    'email': 'vikram.e2e@rec.edu',
                    'phone': '9876533333',
                    'college': 'REC',
                    'year_of_study': 'II Year',
                    'is_leader': False,
                },
            ],
        },
        format='json',
        HTTP_X_CSRFTOKEN=csrf_token_3,
    )
    assert team_book.status_code == 201
    team_booking_id = team_book.json()['id']
    assert len(team_book.json()['members']) == 3

    # 5. Razorpay Order Creation + Signature Verification + Brevo Email Delivery for Team Booking
    with patch('apps.payments.services.create_razorpay_order') as mock_rzp:
        mock_rzp.return_value = {'id': 'order_E2E_TEAM', 'amount': 20000, 'currency': 'INR'}
        ord_res = p_cli.post(
            '/api/payments/orders/',
            {'booking_id': team_booking_id},
            format='json',
            HTTP_X_CSRFTOKEN=csrf_token_3,
        )
    assert ord_res.status_code == 200
    assert ord_res.json()['amount_paise'] == 20000

    settings.EMAIL_PROVIDER = 'brevo'
    settings.EMAIL_PROVIDER_API_KEY = 'xkeysib-test-e2e-only'
    settings.DEFAULT_FROM_EMAIL = 'Film Club REC <fest@filmclubrec.edu>'

    sig = _sign_checkout('order_E2E_TEAM', 'pay_E2E_TEAM', settings.RAZORPAY_KEY_SECRET)
    with patch('apps.notifications.services._post_json') as mock_brevo:
        mock_brevo.return_value = {'messageId': '<e2e-brevo-msg>'}
        ver_res = p_cli.post(
            '/api/payments/verify/',
            {
                'razorpay_order_id': 'order_E2E_TEAM',
                'razorpay_payment_id': 'pay_E2E_TEAM',
                'razorpay_signature': sig,
            },
            format='json',
            HTTP_X_CSRFTOKEN=csrf_token_3,
        )
    assert ver_res.status_code == 200
    confirmed_team = ver_res.json()['booking']
    assert confirmed_team['status'] == Booking.Status.CONFIRMED
    team_ticket = confirmed_team['ticket']
    assert team_ticket['status'] == Ticket.Status.ACTIVE

    # Verify Brevo delivery logged SENT in EmailOutbox
    assert mock_brevo.call_count == 1
    outbox = EmailOutbox.objects.get(booking_id=team_booking_id, template_key='BOOKING_CONFIRMED')
    assert outbox.status == EmailOutbox.Status.SENT
    assert team_ticket['ticket_code'] in mock_brevo.call_args.kwargs['payload']['textContent']

    # 6. Volunteer Login + QR Lookup + Admit + Duplicate Rejection
    v_cli = APIClient(enforce_csrf_checks=True)
    v_csrf = v_cli.get('/api/auth/csrf/').json()['csrfToken']
    v_login = v_cli.post(
        '/api/auth/login/',
        {'email': volunteer.email, 'password': 'VolunteerStrongPass!27'},
        format='json',
        HTTP_X_CSRFTOKEN=v_csrf,
    )
    assert v_login.status_code == 200
    assert v_login.json()['user']['is_checkin_staff'] is True
    v_csrf_2 = v_cli.get('/api/auth/csrf/').json()['csrfToken']

    lookup_res = v_cli.post(
        '/api/checkin/lookup/',
        {'qr_payload': team_ticket['qr_payload'], 'event_slug': team_event.slug},
        format='json',
        HTTP_X_CSRFTOKEN=v_csrf_2,
    )
    assert lookup_res.status_code == 200
    assert lookup_res.json()['outcome'] == 'READY_TO_ADMIT'
    assert lookup_res.json()['ticket']['admit_count'] == 3

    admit_res = v_cli.post(
        '/api/checkin/admit/',
        {'qr_payload': team_ticket['qr_payload'], 'event_slug': team_event.slug},
        format='json',
        HTTP_X_CSRFTOKEN=v_csrf_2,
    )
    assert admit_res.status_code == 200
    assert admit_res.json()['admitted'] is True
    assert admit_res.json()['ticket']['status'] == Ticket.Status.USED

    dup_res = v_cli.post(
        '/api/checkin/admit/',
        {'qr_payload': team_ticket['qr_payload'], 'event_slug': team_event.slug},
        format='json',
        HTTP_X_CSRFTOKEN=v_csrf_2,
    )
    assert dup_res.status_code == 409
    assert dup_res.json()['outcome'] == CheckInLog.Outcome.ALREADY_USED

    # 7. Participant Dashboard Refresh Shows Updated USED Ticket & Pending Individual Booking
    mine_res = p_cli.get('/api/bookings/mine/')
    assert mine_res.status_code == 200
    by_id = {row['id']: row for row in mine_res.json()}
    assert by_id[ind_booking_id]['status'] == Booking.Status.PENDING_PAYMENT
    assert by_id[ind_booking_id]['ticket'] is None
    assert by_id[team_booking_id]['status'] == Booking.Status.CONFIRMED
    assert by_id[team_booking_id]['ticket']['status'] == Ticket.Status.USED
    assert by_id[team_booking_id]['ticket']['checked_in_at'] is not None