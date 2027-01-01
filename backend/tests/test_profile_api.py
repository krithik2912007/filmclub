import pytest
from rest_framework.test import APIClient

from apps.accounts.models import User


ME_URL = '/api/auth/me/'


@pytest.mark.django_db
def test_me_unauthenticated_returns_no_user():
    client = APIClient()
    resp = client.get(ME_URL)
    assert resp.status_code == 200
    assert resp.data == {'authenticated': False, 'user': None}


@pytest.mark.django_db
def test_me_returns_safe_fields_for_authenticated_session_user():
    user = User.objects.create_user(
        email='arun@rajalakshmi.edu.in',
        password='StrongTestPassword!2027',
        full_name='Arun Kumar',
        phone='9876543210',
        role=User.Role.PARTICIPANT,
        is_verified=True,
        google_sub='google-sub-secret-12345',
    )
    client = APIClient()
    client.force_login(user)

    resp = client.get(ME_URL)
    assert resp.status_code == 200
    assert resp.data['authenticated'] is True

    payload = resp.data['user']
    assert payload['id'] == user.id
    assert payload['email'] == 'arun@rajalakshmi.edu.in'
    assert payload['full_name'] == 'Arun Kumar'
    assert payload['phone'] == '9876543210'
    assert payload['role'] == User.Role.PARTICIPANT
    assert payload['is_verified'] is True
    assert payload['is_operations_staff'] is False
    assert payload['is_checkin_staff'] is False
    assert payload['is_event_admin'] is False
    assert payload['is_finance_admin'] is False
    assert payload['is_super_or_tech_admin'] is False

    # Never expose internal/sensitive fields
    for forbidden in ('password', 'google_sub', 'last_login', 'user_permissions', 'groups', 'token'):
        assert forbidden not in payload


@pytest.mark.django_db
def test_me_ignores_spoofed_user_id_and_email_query_params():
    participant = User.objects.create_user(
        email='student1@rajalakshmi.edu.in',
        password='StrongTestPassword!2027',
        full_name='Student One',
        role=User.Role.PARTICIPANT,
        is_verified=True,
    )
    admin = User.objects.create_user(
        email='admin@rajalakshmi.edu.in',
        password='StrongTestPassword!2027',
        full_name='Festival Admin',
        role=User.Role.SUPER_ADMIN,
        is_verified=True,
        is_staff=True,
        is_superuser=True,
    )

    client = APIClient()
    client.force_login(participant)

    resp = client.get(f'{ME_URL}?user_id={admin.id}&id={admin.id}&email={admin.email}')
    assert resp.status_code == 200
    assert resp.data['authenticated'] is True
    assert resp.data['user']['id'] == participant.id
    assert resp.data['user']['email'] == participant.email
    assert resp.data['user']['role'] == User.Role.PARTICIPANT
    assert resp.data['user']['is_super_or_tech_admin'] is False


@pytest.mark.django_db
def test_me_role_flags_match_coordinator_and_super_admin():
    coord = User.objects.create_user(
        email='coord@rajalakshmi.edu.in',
        password='StrongTestPassword!2027',
        full_name='Event Coord',
        role=User.Role.EVENT_COORDINATOR,
        is_verified=True,
    )
    super_admin = User.objects.create_user(
        email='super@rajalakshmi.edu.in',
        password='StrongTestPassword!2027',
        full_name='Super Admin',
        role=User.Role.SUPER_ADMIN,
        is_verified=True,
        is_staff=True,
        is_superuser=True,
    )

    client = APIClient()
    client.force_login(coord)
    coord_resp = client.get(ME_URL)
    assert coord_resp.status_code == 200
    assert coord_resp.data['user']['role'] == User.Role.EVENT_COORDINATOR
    assert coord_resp.data['user']['is_event_admin'] is True
    assert coord_resp.data['user']['is_operations_staff'] is True
    assert coord_resp.data['user']['is_checkin_staff'] is True
    assert coord_resp.data['user']['is_finance_admin'] is False
    assert coord_resp.data['user']['is_super_or_tech_admin'] is False

    client.force_login(super_admin)
    admin_resp = client.get(ME_URL)
    assert admin_resp.status_code == 200
    assert admin_resp.data['user']['role'] == User.Role.SUPER_ADMIN
    assert admin_resp.data['user']['is_event_admin'] is True
    assert admin_resp.data['user']['is_finance_admin'] is True
    assert admin_resp.data['user']['is_super_or_tech_admin'] is True
    assert admin_resp.data['user']['is_operations_staff'] is True
    assert admin_resp.data['user']['is_checkin_staff'] is True


@pytest.mark.django_db
def test_me_returns_unauthenticated_after_logout():
    user = User.objects.create_user(
        email='logouttest@rajalakshmi.edu.in',
        password='StrongTestPassword!2027',
        role=User.Role.PARTICIPANT,
        is_verified=True,
    )
    client = APIClient(enforce_csrf_checks=True)
    client.force_login(user)

    assert client.get(ME_URL).data['authenticated'] is True

    csrf_resp = client.get('/api/auth/csrf/')
    csrf_token = csrf_resp.data['csrfToken']
    logout_resp = client.post(
        '/api/auth/logout/',
        HTTP_X_CSRFTOKEN=csrf_token,
    )
    assert logout_resp.status_code == 200

    after = client.get(ME_URL)
    assert after.status_code == 200
    assert after.data == {'authenticated': False, 'user': None}
