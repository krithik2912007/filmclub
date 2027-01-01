from unittest.mock import patch
import pytest
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.bookings.models import Booking
from apps.events.models import Event

TEST_CLIENT_ID = 'test-ff27-web-client.apps.googleusercontent.com'


def _make_claims(**overrides):
    base = {
        'iss': 'https://accounts.google.com',
        'aud': TEST_CLIENT_ID,
        'sub': 'google-sub-12345',
        'email': 'student@rajalakshmi.edu.in',
        'email_verified': True,
        'name': 'REC Student',
        'exp': 9999999999,
    }
    base.update(overrides)
    return base


@pytest.mark.django_db
def test_google_login_creates_participant_ignores_spoofed_client_fields_and_sets_session(settings):
    settings.GOOGLE_OAUTH_CLIENT_ID = TEST_CLIENT_ID
    settings.GOOGLE_ALLOWED_DOMAINS = ('rajalakshmi.edu.in',)

    cli = APIClient(enforce_csrf_checks=True)
    csrf_token = cli.get('/api/auth/csrf/').json()['csrfToken']

    with patch('apps.accounts.views.google_id_token.verify_oauth2_token', return_value=_make_claims()):
        res = cli.post(
            '/api/auth/google/',
            {
                'credential': 'fake.valid.google-id-token-payload',
                # Spoofed fields must be strictly ignored by the backend
                'email': 'admin@rajalakshmi.edu.in',
                'role': 'SUPER_ADMIN',
                'is_superuser': True,
                'user_id': 1,
            },
            format='json',
            HTTP_X_CSRFTOKEN=csrf_token,
        )

    assert res.status_code == 200, res.data
    body = res.json()
    assert body['authenticated'] is True
    assert body['user']['email'] == 'student@rajalakshmi.edu.in'
    assert body['user']['role'] == User.Role.PARTICIPANT
    assert body['user']['is_superuser'] is False
    assert body['user']['is_staff'] is False

    user = User.objects.get(email='student@rajalakshmi.edu.in')
    assert user.google_sub == 'google-sub-12345'
    assert user.is_verified is True
    assert not user.has_usable_password()
    assert AuditLog.objects.filter(action='GOOGLE_LOGIN_SUCCESS', target_id=str(user.id)).count() == 1

    # Standard Django session cookie authenticates subsequent /api/auth/me/
    me_res = cli.get('/api/auth/me/')
    assert me_res.status_code == 200
    assert me_res.json()['authenticated'] is True
    assert me_res.json()['user']['email'] == 'student@rajalakshmi.edu.in'

    # Logout clears session cookie cleanly
    csrf_after = cli.get('/api/auth/csrf/').json()['csrfToken']
    logout_res = cli.post('/api/auth/logout/', {}, format='json', HTTP_X_CSRFTOKEN=csrf_after)
    assert logout_res.status_code == 200
    assert cli.get('/api/auth/me/').json()['authenticated'] is False


@pytest.mark.django_db
def test_google_login_requires_csrf_token_and_returns_503_when_unconfigured(settings):
    settings.GOOGLE_OAUTH_CLIENT_ID = ''
    cli = APIClient()
    res_unconf = cli.post('/api/auth/google/', {'credential': 'fake.valid.google-id-token-payload'}, format='json')
    assert res_unconf.status_code == 503

    settings.GOOGLE_OAUTH_CLIENT_ID = TEST_CLIENT_ID
    csrf_cli = APIClient(enforce_csrf_checks=True)
    res_no_csrf = csrf_cli.post(
        '/api/auth/google/',
        {'credential': 'fake.valid.google-id-token-payload'},
        format='json',
    )
    assert res_no_csrf.status_code == 403


@pytest.mark.django_db
@pytest.mark.parametrize(
    'mock_effect,expected_status',
    [
        (ValueError('Token expired'), 401),
        (ValueError('Token used too late'), 401),
        (_make_claims(aud='wrong-client-id.apps.googleusercontent.com'), 401),
        (_make_claims(iss='https://evil.example.com'), 401),
        (_make_claims(email_verified=False), 401),
        (_make_claims(sub=''), 401),
        (_make_claims(email='outsider@gmail.com'), 403),
    ],
)
def test_google_login_rejects_invalid_expired_wrong_aud_unverified_and_non_college(
    settings, mock_effect, expected_status
):
    settings.GOOGLE_OAUTH_CLIENT_ID = TEST_CLIENT_ID
    settings.GOOGLE_ALLOWED_DOMAINS = ('rajalakshmi.edu.in',)

    cli = APIClient()
    if isinstance(mock_effect, Exception):
        patcher = patch('apps.accounts.views.google_id_token.verify_oauth2_token', side_effect=mock_effect)
    else:
        patcher = patch('apps.accounts.views.google_id_token.verify_oauth2_token', return_value=mock_effect)

    with patcher:
        res = cli.post(
            '/api/auth/google/',
            {'credential': 'fake.invalid.google-id-token-payload'},
            format='json',
        )

    assert res.status_code == expected_status
    assert User.objects.count() == 0


@pytest.mark.django_db
def test_google_login_links_existing_otp_account_without_duplicates_and_preserves_bookings_and_roles(settings):
    settings.GOOGLE_OAUTH_CLIENT_ID = TEST_CLIENT_ID
    settings.GOOGLE_ALLOWED_DOMAINS = ('rajalakshmi.edu.in',)

    event = Event.objects.create(
        slug='google-link-event',
        official_name='Google Link Event',
        fee_paise=20000,
        is_published=True,
    )
    existing_user = User.objects.create_user(
        email='existing@rajalakshmi.edu.in',
        password='StrongPassword!27',
        full_name='Existing Student',
        phone='9876543210',
        role=User.Role.EVENT_COORDINATOR,
        is_verified=True,
    )
    booking = Booking.objects.create(
        event=event,
        leader=existing_user,
        team_name='Original Crew',
        amount_paise=20000,
        currency='INR',
        status=Booking.Status.CONFIRMED,
    )

    cli = APIClient()
    with patch(
        'apps.accounts.views.google_id_token.verify_oauth2_token',
        return_value=_make_claims(email='existing@rajalakshmi.edu.in', sub='coord-sub-001', name='Google Name'),
    ):
        res = cli.post('/api/auth/google/', {'credential': 'fake.valid.google-id-token-payload'}, format='json')

    assert res.status_code == 200, res.data
    assert User.objects.count() == 1
    existing_user.refresh_from_db()
    assert existing_user.google_sub == 'coord-sub-001'
    assert existing_user.full_name == 'Existing Student'
    assert existing_user.phone == '9876543210'
    assert existing_user.role == User.Role.EVENT_COORDINATOR
    assert Booking.objects.filter(pk=booking.pk, leader=existing_user, status=Booking.Status.CONFIRMED).exists()
    assert AuditLog.objects.filter(action='GOOGLE_LOGIN_LINKED', target_id=str(existing_user.id)).count() == 1

    # Different google_sub claiming same email must be rejected (account takeover prevention)
    with patch(
        'apps.accounts.views.google_id_token.verify_oauth2_token',
        return_value=_make_claims(email='existing@rajalakshmi.edu.in', sub='attacker-sub-999'),
    ):
        conflict_res = APIClient().post(
            '/api/auth/google/',
            {'credential': 'fake.valid.google-id-token-payload'},
            format='json',
        )
    assert conflict_res.status_code == 409
    existing_user.refresh_from_db()
    assert existing_user.google_sub == 'coord-sub-001'


@pytest.mark.django_db
@pytest.mark.parametrize(
    'role,is_staff,is_super',
    [
        (User.Role.SUPER_ADMIN, True, True),
        (User.Role.EVENT_COORDINATOR, False, False),
        (User.Role.PARTICIPANT, False, False),
    ],
)
def test_google_login_preserves_exact_role_and_permissions(settings, role, is_staff, is_super):
    settings.GOOGLE_OAUTH_CLIENT_ID = TEST_CLIENT_ID
    settings.GOOGLE_ALLOWED_DOMAINS = ('rajalakshmi.edu.in',)

    email = f'{role.lower()}@rajalakshmi.edu.in'
    sub = f'sub-{role.lower()}'
    user = User.objects.create_user(
        email=email,
        password='StrongPassword!27',
        role=role,
        is_staff=is_staff,
        is_superuser=is_super,
        is_verified=True,
    )

    cli = APIClient()
    with patch(
        'apps.accounts.views.google_id_token.verify_oauth2_token',
        return_value=_make_claims(email=email, sub=sub),
    ):
        res = cli.post('/api/auth/google/', {'credential': 'fake.valid.google-id-token-payload'}, format='json')

    assert res.status_code == 200
    data = res.json()['user']
    assert data['role'] == role
    assert data['is_staff'] is is_staff
    assert data['is_superuser'] is is_super

    # Verify /api/admin/events/ permission matches role authoritatively
    admin_res = cli.get('/api/admin/events/')
    if role == User.Role.PARTICIPANT:
        assert admin_res.status_code == 403
    else:
        assert admin_res.status_code == 200
    user.refresh_from_db()
    assert user.role == role
