import io
import json
import pytest
from PIL import Image
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.events.models import Event


def make_test_png_bytes() -> bytes:
    buf = io.BytesIO()
    img = Image.new('RGB', (120, 120), color=(200, 59, 40))
    img.save(buf, format='PNG')
    return buf.getvalue()


@pytest.mark.django_db
def test_health_endpoint_connects_to_postgres():
    client = APIClient()
    res = client.get('/api/health/')
    assert res.status_code == 200
    assert res.json()['database'] == 'connected'


@pytest.mark.django_db
def test_non_admin_cannot_access_admin_event_endpoints():
    participant = User.objects.create_user(
        email='student@rec.edu',
        password='StrongPassword123!',
        role=User.Role.PARTICIPANT,
    )
    client = APIClient()

    # Unauthenticated
    res_anon = client.post('/api/admin/events/', {'official_name': 'Blocked'})
    assert res_anon.status_code in (401, 403)

    # Authenticated participant
    client.force_authenticate(user=participant)
    res_part = client.post('/api/admin/events/', {'official_name': 'Blocked'})
    assert res_part.status_code == 403


@pytest.mark.django_db
def test_admin_can_create_dynamic_event_with_disc_image_and_audit_log(tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path
    admin_user = User.objects.create_superuser(
        email='admin@filmclubrec.edu',
        password='AdminPassword123!',
    )
    client = APIClient()
    client.force_authenticate(user=admin_user)

    disc_file = SimpleUploadedFile('poster.png', make_test_png_bytes(), content_type='image/png')
    payload = {
        'official_name': 'Midnight Framing',
        'code': 'MF',
        'category': 'Experimental Cut',
        'registration_mode': 'TEAM',
        'fee_rupees': 350,
        'capacity': 25,
        'min_team_size': 2,
        'max_team_size': 5,
        'is_published': True,
        'is_registration_open': True,
        'day': 'DAY_1',
        'time_slot_label': '10:00 AM — 01:00 PM',
        'venue': 'Indoor Auditorium',
        'is_schedule_published': True,
        'rules': json.dumps(['Original footage only', 'Max runtime 4 mins']),
        'judging_criteria': json.dumps([{'label': 'Visual Tone', 'weight': '50%'}]),
        'coordinators': json.dumps(['Arjun V', 'Priya S']),
        'disc_image': disc_file,
    }

    res = client.post('/api/admin/events/', payload, format='multipart')
    assert res.status_code == 201, res.data
    data = res.json()
    assert data['slug'] == 'midnight-framing'
    assert data['fee_paise'] == 35000
    assert data['fee_rupees'] == 350
    assert data['capacity'] == 25
    assert data['team_label'] == '2–5 Members per Team'
    assert data['disc_image_resolved'] is not None
    assert data['rules'] == ['Original footage only', 'Max runtime 4 mins']

    # Verify audit record created
    assert AuditLog.objects.filter(action='EVENT_CREATED', target_type='Event').count() == 1

    # Verify public API exposes only published event & excludes unpublished drafts
    Event.objects.create(official_name='Secret Draft', is_published=False, fee_paise=10000)
    pub_res = client.get('/api/events/')
    assert pub_res.status_code == 200
    slugs = [ev['slug'] for ev in pub_res.json()]
    assert 'midnight-framing' in slugs
    assert 'secret-draft' not in slugs


@pytest.mark.django_db
def test_individual_mode_enforces_single_member_and_rejects_invalid_team_bounds():
    admin_user = User.objects.create_superuser(
        email='admin2@filmclubrec.edu',
        password='AdminPassword123!',
    )
    client = APIClient()
    client.force_authenticate(user=admin_user)

    # Individual event sets min/max to 1 automatically
    res_ind = client.post(
        '/api/admin/events/',
        {
            'official_name': 'Solo Monologue',
            'registration_mode': 'INDIVIDUAL',
            'fee_rupees': 100,
            'min_team_size': 3,
            'max_team_size': 5,
            'is_published': True,
        },
        format='json',
    )
    assert res_ind.status_code == 201
    assert res_ind.json()['min_team_size'] == 1
    assert res_ind.json()['max_team_size'] == 1

    # Invalid team bounds rejected
    res_bad = client.post(
        '/api/admin/events/',
        {
            'official_name': 'Bad Team Bounds',
            'registration_mode': 'TEAM',
            'min_team_size': 6,
            'max_team_size': 2,
        },
        format='json',
    )
    assert res_bad.status_code == 400


@pytest.mark.django_db
def test_schedule_endpoint_separates_published_and_pending_events():
    Event.objects.create(
        official_name='Confirmed Event',
        is_published=True,
        is_schedule_published=True,
        day=Event.FestivalDay.DAY_1,
        time_slot_label='10:00 AM — 01:00 PM',
        venue='ANEW 101',
    )
    Event.objects.create(
        official_name='Unconfirmed Event',
        is_published=True,
        is_schedule_published=False,
        day=Event.FestivalDay.UNSCHEDULED,
    )

    client = APIClient()
    res = client.get('/api/schedule/')
    assert res.status_code == 200
    body = res.json()
    assert [e['official_name'] for e in body['scheduled']] == ['Confirmed Event']
    assert [e['official_name'] for e in body['pending_confirmation']] == ['Unconfirmed Event']


@pytest.mark.django_db
def test_booking_lists_avoid_n_plus_1_coordinator_queries(django_assert_num_queries):
    from apps.bookings.models import Booking, BookingMember

    coord = User.objects.create_user(
        email='n1.coord@filmclubrec.edu',
        password='StrongPassword2027!',
        role=User.Role.EVENT_COORDINATOR,
        is_verified=True,
    )
    leader = User.objects.create_user(
        email='n1.leader@rec.edu',
        password='StrongPassword2027!',
        is_verified=True,
    )
    ev = Event.objects.create(
        official_name='Zero N1 Event',
        short_name='ZeroN1',
        code='ZN1',
        is_published=True,
        is_registration_open=True,
    )
    ev.assigned_coordinators.add(coord)

    for idx in range(6):
        b = Booking.objects.create(
            event=ev,
            leader=leader,
            booking_ref=f'ZN1-{idx:03d}',
            status=Booking.Status.EXPIRED,
            amount_paise=10000,
        )
        BookingMember.objects.create(
            booking=b,
            full_name=f'L{idx}',
            email=f'l{idx}@rec.edu',
            phone=f'966666660{idx}',
            college='REC',
            year_of_study='I Year',
            is_leader=True,
        )

    cli = APIClient()
    cli.force_authenticate(user=leader)
    with django_assert_num_queries(4):
        resp = cli.get('/api/bookings/mine/')
        assert resp.status_code == 200
        assert len(resp.json()) == 6

    admin = User.objects.create_superuser(email='n1.admin@filmclubrec.edu', password='StrongPassword2027!')
    a_cli = APIClient()
    a_cli.force_authenticate(user=admin)
    with django_assert_num_queries(3):
        adm_resp = a_cli.get('/api/admin/bookings/?page=1&page_size=50')
        assert adm_resp.status_code == 200
        assert adm_resp.json()['count'] == 6
