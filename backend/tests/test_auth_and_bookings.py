from datetime import timedelta
import pytest
from django.core import mail
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import OTPChallenge, User
from apps.bookings.models import Booking
from apps.events.models import Event


@pytest.mark.django_db
def test_signup_email_otp_verification_and_one_time_reuse_blocked():
    client = APIClient()

    res = client.post(
        '/api/auth/signup/',
        {
            'full_name': 'Asha Devi',
            'email': 'Asha@REC.edu',
            'phone': '9876543210',
            'password': 'FilmFestStrongPass!27',
        },
        format='json',
    )
    assert res.status_code == 201
    assert len(mail.outbox) == 1
    body = mail.outbox[0].body
    code = [w for w in body.split() if w.isdigit() and len(w) == 6][0]

    # OTP stored as HMAC hash, never plaintext
    challenge = OTPChallenge.objects.get(email='asha@rec.edu')
    assert challenge.code_hash != code

    # Wrong code increments attempts
    bad = client.post(
        '/api/auth/otp/verify/',
        {'email': 'asha@rec.edu', 'code': '000000', 'purpose': 'SIGNUP_VERIFY'},
        format='json',
    )
    assert bad.status_code == 400
    challenge.refresh_from_db()
    assert challenge.attempts == 1

    # Valid code verifies and signs user in
    ok = client.post(
        '/api/auth/otp/verify/',
        {'email': 'asha@rec.edu', 'code': code, 'purpose': 'SIGNUP_VERIFY'},
        format='json',
    )
    assert ok.status_code == 200
    assert ok.json()['authenticated'] is True
    assert ok.json()['user']['is_verified'] is True

    # Reuse of same OTP must fail
    reuse = client.post(
        '/api/auth/otp/verify/',
        {'email': 'asha@rec.edu', 'code': code, 'purpose': 'SIGNUP_VERIFY'},
        format='json',
    )
    assert reuse.status_code == 400


@pytest.mark.django_db
def test_otp_expiry_brute_force_limit_and_password_reset():
    user = User.objects.create_user(
        email='karthik@rec.edu',
        password='OldPassword!27',
        is_verified=True,
    )
    client = APIClient()

    # Expired OTP rejected
    expired_challenge, expired_code = OTPChallenge.issue(
        user=user, email=user.email, purpose=OTPChallenge.Purpose.PASSWORD_RESET
    )
    expired_challenge.expires_at = timezone.now() - timedelta(minutes=1)
    expired_challenge.save(update_fields=['expires_at'])
    res_exp = client.post(
        '/api/auth/password-reset/',
        {'email': user.email, 'code': expired_code, 'new_password': 'NewStrongPassword!27'},
        format='json',
    )
    assert res_exp.status_code == 400

    # Brute-force max 5 attempts consumes OTP
    fresh_challenge, fresh_code = OTPChallenge.issue(
        user=user, email=user.email, purpose=OTPChallenge.Purpose.PASSWORD_RESET
    )
    for _ in range(5):
        client.post(
            '/api/auth/password-reset/',
            {'email': user.email, 'code': '999999', 'new_password': 'NewStrongPassword!27'},
            format='json',
        )
    fresh_challenge.refresh_from_db()
    assert fresh_challenge.consumed_at is not None

    # Valid fresh OTP resets password
    _, valid_code = OTPChallenge.issue(
        user=user, email=user.email, purpose=OTPChallenge.Purpose.PASSWORD_RESET
    )
    res_ok = client.post(
        '/api/auth/password-reset/',
        {'email': user.email, 'code': valid_code, 'new_password': 'NewStrongPassword!27'},
        format='json',
    )
    assert res_ok.status_code == 200
    user.refresh_from_db()
    assert user.check_password('NewStrongPassword!27') is True


@pytest.mark.django_db
def test_booking_authoritative_fee_team_validation_and_multi_event():
    leader = User.objects.create_user(
        email='leader@rec.edu',
        password='StrongPassword!27',
        full_name='Meera Nair',
        phone='9876543210',
        is_verified=True,
    )
    team_ev = Event.objects.create(
        slug='the-marquee',
        official_name='Screening / The Marquee',
        registration_mode=Event.RegistrationMode.TEAM,
        fee_paise=50000,
        min_team_size=2,
        max_team_size=4,
        is_published=True,
        is_registration_open=True,
    )
    solo_ev = Event.objects.create(
        slug='maaruvedam',
        official_name='Maaruvedam',
        registration_mode=Event.RegistrationMode.INDIVIDUAL,
        fee_paise=10000,
        min_team_size=1,
        max_team_size=1,
        is_published=True,
        is_registration_open=True,
    )

    client = APIClient()
    client.force_authenticate(user=leader)

    # Duplicate member email rejected
    dup_res = client.post(
        '/api/bookings/',
        {
            'event_slug': team_ev.slug,
            'team_name': 'Kino Crew',
            'members': [
                {'full_name': 'Meera Nair', 'email': 'leader@rec.edu', 'phone': '9876543210', 'college': 'REC', 'year_of_study': 'III Year', 'is_leader': True},
                {'full_name': 'Clone', 'email': 'LEADER@rec.edu', 'phone': '9876543211', 'college': 'REC', 'year_of_study': 'II Year'},
            ],
        },
        format='json',
    )
    assert dup_res.status_code == 400

    # Valid team booking snapshots authoritative fee ₹500 even if client tries tampering
    res_team = client.post(
        '/api/bookings/',
        {
            'event_slug': team_ev.slug,
            'team_name': 'Kino Crew',
            'amount_paise': 1,  # tamper attempt ignored
            'members': [
                {'full_name': 'Meera Nair', 'email': 'leader@rec.edu', 'phone': '9876543210', 'college': 'REC', 'year_of_study': 'III Year', 'is_leader': True},
                {'full_name': 'Arjun K', 'email': 'arjun@rec.edu', 'phone': '9876543211', 'college': 'REC', 'year_of_study': 'II Year'},
            ],
        },
        format='json',
    )
    assert res_team.status_code == 201, res_team.data
    assert res_team.json()['amount_paise'] == 50000
    assert res_team.json()['status'] == 'PENDING_PAYMENT'

    # Duplicate active booking for same leader + same event returns 409 Conflict
    res_dup_booking = client.post(
        '/api/bookings/',
        {
            'event_slug': team_ev.slug,
            'team_name': 'Kino Crew 2',
            'members': [
                {'full_name': 'Meera Nair', 'email': 'leader@rec.edu', 'phone': '9876543210', 'college': 'REC', 'year_of_study': 'III Year', 'is_leader': True},
                {'full_name': 'Priya V', 'email': 'priya@rec.edu', 'phone': '9876543212', 'college': 'REC', 'year_of_study': 'II Year'},
            ],
        },
        format='json',
    )
    assert res_dup_booking.status_code == 409

    # Same user CAN book a different event independently (Maaruvedam ₹100)
    res_solo = client.post(
        '/api/bookings/',
        {
            'event_slug': solo_ev.slug,
            'members': [
                {'full_name': 'Meera Nair', 'email': 'leader@rec.edu', 'phone': '9876543210', 'college': 'REC', 'year_of_study': 'III Year', 'is_leader': True},
            ],
        },
        format='json',
    )
    assert res_solo.status_code == 201
    assert res_solo.json()['amount_paise'] == 10000
    assert res_solo.json()['booking_type'] == 'INDIVIDUAL'


@pytest.mark.django_db
def test_capacity_reservation_cancellation_and_user_isolation():
    u1 = User.objects.create_user(email='u1@rec.edu', password='StrongPassword!27', is_verified=True)
    u2 = User.objects.create_user(email='u2@rec.edu', password='StrongPassword!27', is_verified=True)

    capped_ev = Event.objects.create(
        slug='limited-lab',
        official_name='Limited Lab',
        registration_mode=Event.RegistrationMode.INDIVIDUAL,
        fee_paise=15000,
        capacity=1,
        is_published=True,
        is_registration_open=True,
    )

    c1 = APIClient()
    c1.force_authenticate(user=u1)
    r1 = c1.post(
        '/api/bookings/',
        {
            'event_slug': capped_ev.slug,
            'members': [{'full_name': 'U1', 'email': 'u1@rec.edu', 'phone': '9111111111', 'college': 'REC', 'year_of_study': 'I Year', 'is_leader': True}],
        },
        format='json',
    )
    assert r1.status_code == 201
    b1_id = r1.json()['id']

    # Second user blocked while seat is reserved
    c2 = APIClient()
    c2.force_authenticate(user=u2)
    r2 = c2.post(
        '/api/bookings/',
        {
            'event_slug': capped_ev.slug,
            'members': [{'full_name': 'U2', 'email': 'u2@rec.edu', 'phone': '9222222222', 'college': 'REC', 'year_of_study': 'II Year', 'is_leader': True}],
        },
        format='json',
    )
    assert r2.status_code == 409

    # User 2 cannot view or cancel User 1's booking
    assert c2.get(f'/api/bookings/{b1_id}/').status_code == 404
    assert c2.post(f'/api/bookings/{b1_id}/cancel/').status_code == 404

    # User 1 cancels pending booking -> seat opens for User 2
    assert c1.post(f'/api/bookings/{b1_id}/cancel/').status_code == 200
    r2_retry = c2.post(
        '/api/bookings/',
        {
            'event_slug': capped_ev.slug,
            'members': [{'full_name': 'U2', 'email': 'u2@rec.edu', 'phone': '9222222222', 'college': 'REC', 'year_of_study': 'II Year', 'is_leader': True}],
        },
        format='json',
    )
    assert r2_retry.status_code == 201
    assert Booking.objects.filter(leader=u2, event=capped_ev).count() == 1
