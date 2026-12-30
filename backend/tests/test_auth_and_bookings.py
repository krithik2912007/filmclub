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
def test_reservation_hold_expiry_resume_and_user_isolation():
    from apps.bookings.services import RESERVATION_HOLD_SECONDS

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
    b1_data = r1.json()
    b1_id = b1_data['id']
    assert RESERVATION_HOLD_SECONDS == 450
    assert 420 <= b1_data['remaining_seconds'] <= 450

    # Second user blocked while 7m 30s seat hold is active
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

    # Mandatory no-cancellation policy: /cancel/ endpoint removed for all users
    assert c1.post(f'/api/bookings/{b1_id}/cancel/').status_code == 404
    assert c2.post(f'/api/bookings/{b1_id}/cancel/').status_code == 404

    # User 2 cannot view, edit, or resume User 1's booking
    assert c2.get(f'/api/bookings/{b1_id}/').status_code == 404
    assert c2.patch(f'/api/bookings/{b1_id}/', {'team_name': 'Hijack'}, format='json').status_code == 404
    assert c2.post(f'/api/bookings/{b1_id}/resume/').status_code == 404

    # Once User 1's 7m 30s hold elapses without payment, User 2 cleanly acquires the seat
    Booking.objects.filter(pk=b1_id).update(
        reservation_expires_at=timezone.now() - timedelta(seconds=15)
    )
    r2_retry = c2.post(
        '/api/bookings/',
        {
            'event_slug': capped_ev.slug,
            'members': [{'full_name': 'U2', 'email': 'u2@rec.edu', 'phone': '9222222222', 'college': 'REC', 'year_of_study': 'II Year', 'is_leader': True}],
        },
        format='json',
    )
    assert r2_retry.status_code == 201
    assert Booking.objects.get(pk=b1_id).status == Booking.Status.EXPIRED
    assert Booking.objects.filter(leader=u2, event=capped_ev).count() == 1

    # User 1 tries to resume saved EXPIRED registration while event full -> 409
    assert c1.post(f'/api/bookings/{b1_id}/resume/').status_code == 409

    # When organizer expands capacity, User 1 resumes saved EXPIRED booking without re-entering details
    capped_ev.capacity = 2
    capped_ev.save(update_fields=['capacity'])
    resume_ok = c1.post(f'/api/bookings/{b1_id}/resume/')
    assert resume_ok.status_code == 200
    assert resume_ok.json()['status'] == Booking.Status.PENDING_PAYMENT
    assert 420 <= resume_ok.json()['remaining_seconds'] <= 450


@pytest.mark.django_db(transaction=True)
def test_concurrent_otp_verify_and_resend_cooldown_are_atomic():
    from concurrent.futures import ThreadPoolExecutor
    from django.core.cache import cache
    from django.db import connections
    from apps.accounts.models import OTPChallenge

    cache.clear()
    try:
        user = User.objects.create_user(
            email='otp.race@rec.edu',
            password='StrongPassword2027!',
            full_name='OTP Race User',
            is_verified=False,
        )
        _, raw_code = OTPChallenge.issue(
            user=user,
            email=user.email,
            purpose=OTPChallenge.Purpose.SIGNUP_VERIFY,
        )

        def _verify(idx: int):
            connections.close_all()
            try:
                cli = APIClient()
                return cli.post(
                    '/api/auth/otp/verify/',
                    {'email': user.email, 'code': raw_code, 'purpose': OTPChallenge.Purpose.SIGNUP_VERIFY},
                    format='json',
                    REMOTE_ADDR=f'10.0.1.{idx + 10}',
                ).status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = sorted(pool.map(_verify, range(4)))

        assert results == [200, 400, 400, 400]
        user.refresh_from_db()
        assert user.is_verified is True

        # Cooldown blocks concurrent resend bursts atomically across distinct client IPs
        def _send(idx: int):
            connections.close_all()
            try:
                cli = APIClient()
                return cli.post(
                    '/api/auth/otp/send/',
                    {'email': user.email, 'purpose': OTPChallenge.Purpose.LOGIN_OTP},
                    format='json',
                    REMOTE_ADDR=f'10.0.2.{idx + 10}',
                ).status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=3) as pool:
            send_statuses = sorted(pool.map(_send, range(3)))

        assert send_statuses == [200, 429, 429]
    finally:
        cache.clear()


@pytest.mark.django_db(transaction=True)
def test_participants_capacity_mode_concurrency_legacy_fallback_and_admin_validation():
    from concurrent.futures import ThreadPoolExecutor
    from django.db import connection, connections
    from django.core.files.uploadedfile import SimpleUploadedFile
    from unittest.mock import patch
    from apps.bookings.services import count_booking_capacity_units, count_occupied_capacity_units

    admin = User.objects.create_superuser(email='cap.admin@filmclubrec.edu', password='StrongPassword2027!')
    ev = Event.objects.create(
        slug='seat-cap-event',
        official_name='SEAT CAP EVENT',
        short_name='SeatCap',
        code='SC',
        category='Team',
        registration_mode=Event.RegistrationMode.TEAM,
        capacity=5,
        capacity_unit=Event.CapacityUnit.PARTICIPANTS,
        min_team_size=2,
        max_team_size=4,
        fee_paise=10000,
        is_published=True,
        is_registration_open=True,
    )

    # Confirm default unit count parity & legacy 0-member fallback (= 1 participant)
    assert count_booking_capacity_units(booking_type='TEAM', member_count=0, unit='PARTICIPANTS') == 1
    assert count_booking_capacity_units(booking_type='INDIVIDUAL', member_count=0, unit='PARTICIPANTS') == 1

    # 3-member booking takes 3/5 participant seats -> 2 remaining
    u1 = User.objects.create_user(email='u1.cap@rec.edu', password='StrongPassword2027!', is_verified=True)
    c1 = APIClient()
    c1.force_authenticate(user=u1)
    r1 = c1.post(
        '/api/bookings/',
        {
            'event_slug': ev.slug,
            'team_name': 'Alpha Trio',
            'members': [
                {'full_name': 'A1', 'email': 'a1@rec.edu', 'phone': '9000000001', 'college': 'REC', 'year_of_study': 'I Year', 'is_leader': True},
                {'full_name': 'A2', 'email': 'a2@rec.edu', 'phone': '9000000002', 'college': 'REC', 'year_of_study': 'II Year'},
                {'full_name': 'A3', 'email': 'a3@rec.edu', 'phone': '9000000003', 'college': 'REC', 'year_of_study': 'III Year'},
            ],
        },
        format='json',
    )
    assert r1.status_code == 201

    pub = APIClient().get(f'/api/events/{ev.slug}/').json()
    assert pub['capacity_unit'] == 'PARTICIPANTS'
    assert pub['remaining_capacity'] == 2

    # Concurrent 2-member teams compete for the final 2 seats across separate PostgreSQL connections
    u2 = User.objects.create_user(email='u2.cap@rec.edu', password='StrongPassword2027!', is_verified=True)
    u3 = User.objects.create_user(email='u3.cap@rec.edu', password='StrongPassword2027!', is_verified=True)

    def _race_team(usr, tag):
        connections.close_all()
        try:
            cli = APIClient()
            cli.force_authenticate(user=usr)
            return cli.post(
                '/api/bookings/',
                {
                    'event_slug': ev.slug,
                    'team_name': f'Duo {tag}',
                    'members': [
                        {'full_name': f'{tag}1', 'email': f'{tag}1@rec.edu', 'phone': f'9100000{tag}01', 'college': 'REC', 'year_of_study': 'II Year', 'is_leader': True},
                        {'full_name': f'{tag}2', 'email': f'{tag}2@rec.edu', 'phone': f'9100000{tag}02', 'college': 'REC', 'year_of_study': 'II Year'},
                    ],
                },
                format='json',
            ).status_code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        f2 = pool.submit(_race_team, u2, '2')
        f3 = pool.submit(_race_team, u3, '3')
        statuses = sorted([f2.result(), f3.result()])

    assert statuses == [201, 409]
    assert count_occupied_capacity_units(ev, timezone.now()) == 5

    # Legacy confirmed booking with 0 members counts as 1 participant consistently
    u_leg = User.objects.create_user(email='legacy@rec.edu', password='StrongPassword2027!', is_verified=True)
    Booking.objects.create(
        event=ev,
        leader=u_leg,
        booking_ref='LEGACY-01',
        booking_type=Event.RegistrationMode.TEAM,
        status=Booking.Status.CONFIRMED,
        amount_paise=10000,
    )
    assert count_occupied_capacity_units(ev, timezone.now()) == 6

    # Admin capacity validation: inspect occupancy & reject lowering below 6 participants
    a_cli = APIClient()
    a_cli.force_authenticate(user=admin)
    ev_detail = a_cli.get(f'/api/admin/events/{ev.id}/').json()
    assert ev_detail['occupied_bookings'] == 3
    assert ev_detail['occupied_participants'] == 6
    assert ev_detail['pending_bookings_count'] == 2
    assert ev_detail['pending_participants_count'] == 5

    bad_patch = a_cli.patch(
        f'/api/admin/events/{ev.id}/',
        {'capacity': 5, 'capacity_unit': 'PARTICIPANTS'},
        format='json',
    )
    assert bad_patch.status_code == 400
    assert a_cli.patch(f'/api/admin/events/{ev.id}/', {'capacity': 6, 'capacity_unit': 'PARTICIPANTS'}, format='json').status_code == 200

    # Verify disc_image storage upload happens strictly OUTSIDE DB transaction/lock
    import io
    from PIL import Image

    buf = io.BytesIO()
    Image.new('RGB', (16, 16), color=(180, 40, 40)).save(buf, format='PNG')
    fake_png = SimpleUploadedFile('disc.png', buf.getvalue(), content_type='image/png')

    atomic_states_on_save: list[bool] = []
    field_storage = Event._meta.get_field('disc_image').storage
    orig_save = field_storage.save

    def _spy_save(name, content, *args, **kwargs):
        atomic_states_on_save.append(connection.in_atomic_block)
        return orig_save(name, content, *args, **kwargs)

    with patch.object(field_storage, 'save', side_effect=_spy_save):
        img_res = a_cli.patch(f'/api/admin/events/{ev.id}/', {'disc_image': fake_png}, format='multipart')
        assert img_res.status_code == 200
    assert atomic_states_on_save == [False]


@pytest.mark.django_db(transaction=True)
def test_duplicate_participant_email_blocked_same_event_and_concurrent():
    from concurrent.futures import ThreadPoolExecutor
    from django.db import connections

    l1 = User.objects.create_user(email='lead1@rec.edu', password='StrongPassword!27', is_verified=True)
    l2 = User.objects.create_user(email='lead2@rec.edu', password='StrongPassword!27', is_verified=True)
    l3 = User.objects.create_user(email='lead3@rec.edu', password='StrongPassword!27', is_verified=True)

    ev_a = Event.objects.create(
        slug='dup-email-event-a',
        official_name='Dup Email Event A',
        registration_mode=Event.RegistrationMode.TEAM,
        fee_paise=10000,
        capacity=10,
        min_team_size=2,
        max_team_size=4,
        is_published=True,
        is_registration_open=True,
    )
    ev_b = Event.objects.create(
        slug='dup-email-event-b',
        official_name='Dup Email Event B',
        registration_mode=Event.RegistrationMode.TEAM,
        fee_paise=10000,
        capacity=10,
        min_team_size=2,
        max_team_size=4,
        is_published=True,
        is_registration_open=True,
    )

    # Concurrent registrations by lead1 and lead2 both including SharedCrew@REC.edu in Event A
    def _post_team(user, team_name, crew_email):
        connections.close_all()
        try:
            c = APIClient()
            c.force_authenticate(user=user)
            return c.post(
                '/api/bookings/',
                {
                    'event_slug': ev_a.slug,
                    'team_name': team_name,
                    'members': [
                        {'full_name': 'Leader', 'email': user.email, 'phone': '9876543001', 'college': 'REC', 'year_of_study': 'III Year', 'is_leader': True},
                        {'full_name': 'Shared Crew', 'email': crew_email, 'phone': '9876543002', 'college': 'REC', 'year_of_study': 'II Year'},
                    ],
                },
                format='json',
            ).status_code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_post_team, l1, 'Alpha Crew', 'SharedCrew@REC.edu')
        f2 = pool.submit(_post_team, l2, 'Beta Crew', 'sharedcrew@rec.edu')
        codes = sorted([f1.result(), f2.result()])

    assert codes == [201, 400]

    # Same participant email IS allowed in a DIFFERENT event (Event B)
    c3 = APIClient()
    c3.force_authenticate(user=l3)
    diff_ev_res = c3.post(
        '/api/bookings/',
        {
            'event_slug': ev_b.slug,
            'team_name': 'Cross Event Crew',
            'members': [
                {'full_name': 'Leader 3', 'email': l3.email, 'phone': '9876543003', 'college': 'REC', 'year_of_study': 'III Year', 'is_leader': True},
                {'full_name': 'Shared Crew', 'email': 'sharedcrew@rec.edu', 'phone': '9876543002', 'college': 'REC', 'year_of_study': 'II Year'},
            ],
        },
        format='json',
    )
    assert diff_ev_res.status_code == 201

    # Once Event A winning hold expires, lead3 can register SharedCrew in Event A
    Booking.objects.filter(event=ev_a).update(
        status=Booking.Status.EXPIRED,
        reservation_expires_at=timezone.now() - timedelta(minutes=2),
    )
    after_exp_res = c3.post(
        '/api/bookings/',
        {
            'event_slug': ev_a.slug,
            'team_name': 'Post Expiry Crew',
            'members': [
                {'full_name': 'Leader 3', 'email': l3.email, 'phone': '9876543003', 'college': 'REC', 'year_of_study': 'III Year', 'is_leader': True},
                {'full_name': 'Shared Crew', 'email': 'sharedcrew@rec.edu', 'phone': '9876543002', 'college': 'REC', 'year_of_study': 'II Year'},
            ],
        },
        format='json',
    )
    assert after_exp_res.status_code == 201


@pytest.mark.django_db(transaction=True)
def test_unpaid_booking_edit_patch_and_concurrent_confirm_race(settings):
    import hashlib
    import hmac
    from concurrent.futures import ThreadPoolExecutor
    from unittest.mock import patch
    from django.db import connections

    settings.RAZORPAY_KEY_ID = 'rzp_test_local_unit'
    settings.RAZORPAY_KEY_SECRET = 'test_secret_123456'

    u1 = User.objects.create_user(email='edit_u1@rec.edu', password='StrongPassword!27', is_verified=True)
    u2 = User.objects.create_user(email='edit_u2@rec.edu', password='StrongPassword!27', is_verified=True)
    ev = Event.objects.create(
        slug='unpaid-edit-race',
        official_name='Unpaid Edit Race',
        registration_mode=Event.RegistrationMode.TEAM,
        fee_paise=10000,
        capacity=2,
        capacity_unit=Event.CapacityUnit.PARTICIPANTS,
        min_team_size=1,
        max_team_size=3,
        is_published=True,
        is_registration_open=True,
    )

    c1 = APIClient()
    c1.force_authenticate(user=u1)
    create_res = c1.post(
        '/api/bookings/',
        {
            'event_slug': ev.slug,
            'team_name': 'Draft Crew',
            'members': [
                {'full_name': 'Leader One', 'email': u1.email, 'phone': '9876543010', 'college': 'REC', 'year_of_study': 'III Year', 'is_leader': True},
            ],
        },
        format='json',
    )
    assert create_res.status_code == 201
    b_id = create_res.json()['id']

    # Non-owner blocked with 404
    c2 = APIClient()
    c2.force_authenticate(user=u2)
    assert c2.patch(f'/api/bookings/{b_id}/', {'team_name': 'Steal'}, format='json').status_code == 404

    # Adding a 2nd member within remaining capacity succeeds while active PENDING_PAYMENT
    patch_ok = c1.patch(
        f'/api/bookings/{b_id}/',
        {
            'team_name': 'Updated Crew',
            'members': [
                {'full_name': 'Leader One', 'email': u1.email, 'phone': '9876543010', 'college': 'REC', 'year_of_study': 'III Year', 'is_leader': True},
                {'full_name': 'Member Two', 'email': 'm2@rec.edu', 'phone': '9876543011', 'college': 'REC', 'year_of_study': 'II Year'},
            ],
        },
        format='json',
    )
    assert patch_ok.status_code == 200
    assert patch_ok.json()['team_name'] == 'Updated Crew'
    assert len(patch_ok.json()['members']) == 2

    # Trying to add a 3rd member exceeding event capacity=2 (PARTICIPANTS) is rejected with 409
    patch_over = c1.patch(
        f'/api/bookings/{b_id}/',
        {
            'team_name': 'Too Large',
            'members': [
                {'full_name': 'Leader One', 'email': u1.email, 'phone': '9876543010', 'college': 'REC', 'year_of_study': 'III Year', 'is_leader': True},
                {'full_name': 'Member Two', 'email': 'm2@rec.edu', 'phone': '9876543011', 'college': 'REC', 'year_of_study': 'II Year'},
                {'full_name': 'Member Three', 'email': 'm3@rec.edu', 'phone': '9876543012', 'college': 'REC', 'year_of_study': 'I Year'},
            ],
        },
        format='json',
    )
    assert patch_over.status_code == 409

    # Create Razorpay order, then race PATCH vs POST verify
    with patch('apps.payments.services.create_razorpay_order') as mock_rzp:
        mock_rzp.return_value = {'id': 'order_EDIT_RACE', 'amount': 10000, 'currency': 'INR'}
        assert c1.post('/api/payments/orders/', {'booking_id': b_id}, format='json').status_code == 200

    sig = hmac.new(
        settings.RAZORPAY_KEY_SECRET.encode('utf-8'),
        b'order_EDIT_RACE|pay_EDIT_RACE',
        hashlib.sha256,
    ).hexdigest()

    def _run_patch():
        connections.close_all()
        try:
            cli = APIClient()
            cli.force_authenticate(user=u1)
            return cli.patch(
                f'/api/bookings/{b_id}/',
                {
                    'team_name': 'Final Race Name',
                    'members': [
                        {'full_name': 'Leader One', 'email': u1.email, 'phone': '9876543010', 'college': 'REC', 'year_of_study': 'III Year', 'is_leader': True},
                        {'full_name': 'Member Two', 'email': 'm2@rec.edu', 'phone': '9876543011', 'college': 'REC', 'year_of_study': 'II Year'},
                    ],
                },
                format='json',
            ).status_code
        finally:
            connections.close_all()

    def _run_verify():
        connections.close_all()
        try:
            cli = APIClient()
            cli.force_authenticate(user=u1)
            return cli.post(
                '/api/payments/verify/',
                {'razorpay_order_id': 'order_EDIT_RACE', 'razorpay_payment_id': 'pay_EDIT_RACE', 'razorpay_signature': sig},
                format='json',
            ).status_code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_patch = pool.submit(_run_patch)
        f_verify = pool.submit(_run_verify)
        patch_code = f_patch.result()
        verify_code = f_verify.result()

    assert verify_code == 200
    assert patch_code in {200, 409}
    assert Booking.objects.get(pk=b_id).status == Booking.Status.CONFIRMED
    # Editing AFTER confirmation is always blocked
    post_confirm_patch = c1.patch(
        f'/api/bookings/{b_id}/',
        {
            'team_name': 'Late Edit',
            'members': [
                {'full_name': 'Leader One', 'email': u1.email, 'phone': '9876543010', 'college': 'REC', 'year_of_study': 'III Year', 'is_leader': True},
                {'full_name': 'Member Two', 'email': 'm2@rec.edu', 'phone': '9876543011', 'college': 'REC', 'year_of_study': 'II Year'},
            ],
        },
        format='json',
    )
    assert post_confirm_patch.status_code == 409
