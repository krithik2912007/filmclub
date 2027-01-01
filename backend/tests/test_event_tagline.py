import pytest
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.events.models import Event


@pytest.mark.django_db
def test_event_tagline_edit_permissions_validation_and_public_consistency():
    super_admin = User.objects.create_superuser(
        email='admin_tag@filmclubrec.edu',
        password='StrongPassword!27',
    )
    coordinator = User.objects.create_user(
        email='coord_tag@filmclubrec.edu',
        password='StrongPassword!27',
        role=User.Role.EVENT_COORDINATOR,
    )
    participant = User.objects.create_user(
        email='student_tag@rec.edu',
        password='StrongPassword!27',
        role=User.Role.PARTICIPANT,
    )

    assigned = Event.objects.create(
        slug='assigned-tagline-ev',
        official_name='Assigned Tagline Event',
        tagline='Original assigned quote.',
        is_published=True,
    )
    assigned.assigned_coordinators.add(coordinator)

    other = Event.objects.create(
        slug='other-tagline-ev',
        official_name='Other Tagline Event',
        tagline='Original other quote.',
        is_published=True,
    )

    # Unauthenticated and Participant denied
    assert APIClient().patch(
        f'/api/admin/events/{assigned.id}/', {'tagline': 'Blocked'}, format='json'
    ).status_code in (401, 403)
    part_cli = APIClient()
    part_cli.force_authenticate(user=participant)
    assert part_cli.patch(
        f'/api/admin/events/{assigned.id}/', {'tagline': 'Blocked'}, format='json'
    ).status_code == 403

    # Coordinator can edit assigned event tagline (and trims whitespace)
    coord_cli = APIClient()
    coord_cli.force_authenticate(user=coordinator)
    ok_coord = coord_cli.patch(
        f'/api/admin/events/{assigned.id}/',
        {'tagline': '  Cinema speaks louder in the dark.  '},
        format='json',
    )
    assert ok_coord.status_code == 200, ok_coord.data
    assert ok_coord.json()['tagline'] == 'Cinema speaks louder in the dark.'

    # Public list & detail return the exact same tagline
    pub_detail = APIClient().get(f'/api/events/{assigned.slug}/').json()
    pub_list = APIClient().get('/api/events/').json()
    list_item = next(e for e in pub_list if e['slug'] == assigned.slug)
    assert pub_detail['tagline'] == 'Cinema speaks louder in the dark.'
    assert list_item['tagline'] == 'Cinema speaks louder in the dark.'

    # Coordinator CANNOT edit unassigned event tagline
    denied_coord = coord_cli.patch(
        f'/api/admin/events/{other.id}/',
        {'tagline': 'Unauthorized change'},
        format='json',
    )
    assert denied_coord.status_code in (403, 404)
    other.refresh_from_db()
    assert other.tagline == 'Original other quote.'

    # Validation rejects > 240 chars
    too_long = 'A' * 241
    bad_len = coord_cli.patch(
        f'/api/admin/events/{assigned.id}/',
        {'tagline': too_long},
        format='json',
    )
    assert bad_len.status_code == 400

    # Admin can edit any event and clear tagline to blank string cleanly
    admin_cli = APIClient()
    admin_cli.force_authenticate(user=super_admin)
    ok_admin = admin_cli.patch(
        f'/api/admin/events/{other.id}/',
        {'tagline': 'Admin updated quote.'},
        format='json',
    )
    assert ok_admin.status_code == 200
    assert ok_admin.json()['tagline'] == 'Admin updated quote.'

    clear_res = admin_cli.patch(
        f'/api/admin/events/{other.id}/',
        {'tagline': '   '},
        format='json',
    )
    assert clear_res.status_code == 200
    assert clear_res.json()['tagline'] == ''
