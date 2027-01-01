import io
import json
import pytest
from PIL import Image
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.events.models import Event


def make_test_image_bytes(color=(180, 40, 40), size=(80, 80), fmt='PNG') -> bytes:
    buf = io.BytesIO()
    img = Image.new('RGB', size, color=color)
    img.save(buf, format=fmt)
    return buf.getvalue()


@pytest.mark.django_db
def test_homepage_site_settings_public_read_and_admin_rbac(tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path

    super_admin = User.objects.create_superuser(
        email='super_bg@filmclubrec.edu',
        password='StrongPassword!27',
        full_name='Super Admin',
    )
    coordinator = User.objects.create_user(
        email='coord_bg@filmclubrec.edu',
        password='StrongPassword!27',
        role=User.Role.EVENT_COORDINATOR,
    )
    finance = User.objects.create_user(
        email='fin_bg@filmclubrec.edu',
        password='StrongPassword!27',
        role=User.Role.FINANCE_ADMIN,
    )
    participant = User.objects.create_user(
        email='student_bg@filmclubrec.edu',
        password='StrongPassword!27',
        role=User.Role.PARTICIPANT,
    )

    # Public GET returns empty settings cleanly
    anon = APIClient()
    pub_init = anon.get('/api/site-settings/')
    assert pub_init.status_code == 200
    assert pub_init.json()['homepage_bg_desktop_resolved'] is None
    assert pub_init.json()['homepage_bg_mobile_resolved'] is None

    # Non-admin roles cannot PATCH or GET admin site settings
    assert anon.patch('/api/admin/site-settings/', {}).status_code in (401, 403)
    for denied_user in (coordinator, finance, participant):
        cli = APIClient()
        cli.force_authenticate(user=denied_user)
        assert cli.get('/api/admin/site-settings/').status_code == 403
        assert cli.patch('/api/admin/site-settings/', {}).status_code == 403

    # Admin uploads desktop and mobile independently
    admin_cli = APIClient()
    admin_cli.force_authenticate(user=super_admin)

    desk_file = SimpleUploadedFile(
        'home_desk.png', make_test_image_bytes((30, 60, 90)), content_type='image/png'
    )
    res_desk = admin_cli.patch(
        '/api/admin/site-settings/',
        {'homepage_bg_desktop': desk_file},
        format='multipart',
    )
    assert res_desk.status_code == 200, res_desk.data
    desk_url = res_desk.json()['homepage_bg_desktop_resolved']
    assert desk_url is not None
    assert res_desk.json()['homepage_bg_mobile_resolved'] is None

    mob_file = SimpleUploadedFile(
        'home_mob.png', make_test_image_bytes((90, 30, 60)), content_type='image/png'
    )
    res_mob = admin_cli.patch(
        '/api/admin/site-settings/',
        {'homepage_bg_mobile': mob_file},
        format='multipart',
    )
    assert res_mob.status_code == 200, res_mob.data
    assert res_mob.json()['homepage_bg_desktop_resolved'] == desk_url
    mob_url = res_mob.json()['homepage_bg_mobile_resolved']
    assert mob_url is not None

    # Public endpoint reflects both persisted backgrounds
    pub_after = anon.get('/api/site-settings/')
    assert pub_after.status_code == 200
    assert pub_after.json()['homepage_bg_desktop_resolved'] == desk_url
    assert pub_after.json()['homepage_bg_mobile_resolved'] == mob_url

    # Clearing desktop does not disturb mobile
    res_clear = admin_cli.patch(
        '/api/admin/site-settings/',
        {'clear_homepage_bg_desktop': 'true'},
        format='multipart',
    )
    assert res_clear.status_code == 200
    assert res_clear.json()['homepage_bg_desktop_resolved'] is None
    assert res_clear.json()['homepage_bg_mobile_resolved'] == mob_url

    assert AuditLog.objects.filter(action='SITE_SETTINGS_UPDATED').count() == 3


@pytest.mark.django_db
def test_event_hero_backgrounds_admin_and_scoped_coordinator(tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path

    super_admin = User.objects.create_superuser(
        email='super_evbg@filmclubrec.edu',
        password='StrongPassword!27',
    )
    coordinator = User.objects.create_user(
        email='coord_evbg@filmclubrec.edu',
        password='StrongPassword!27',
        role=User.Role.EVENT_COORDINATOR,
    )
    assigned_ev = Event.objects.create(
        official_name='Assigned Hero Event',
        is_published=True,
        fee_paise=20000,
    )
    assigned_ev.assigned_coordinators.add(coordinator)

    other_ev = Event.objects.create(
        official_name='Other Hero Event',
        is_published=True,
        fee_paise=20000,
    )

    coord_cli = APIClient()
    coord_cli.force_authenticate(user=coordinator)

    # Coordinator can upload desktop & mobile hero bg for assigned event
    res_ok = coord_cli.patch(
        f'/api/admin/events/{assigned_ev.id}/',
        {
            'hero_bg_desktop': SimpleUploadedFile(
                'hero_d.png', make_test_image_bytes((10, 20, 30)), content_type='image/png'
            ),
            'hero_bg_mobile': SimpleUploadedFile(
                'hero_m.png', make_test_image_bytes((30, 20, 10)), content_type='image/png'
            ),
        },
        format='multipart',
    )
    assert res_ok.status_code == 200, res_ok.data
    desk_url = res_ok.json()['hero_bg_desktop_resolved']
    mob_url = res_ok.json()['hero_bg_mobile_resolved']
    assert desk_url is not None
    assert mob_url is not None

    # Public event endpoint exposes backgrounds only on that event
    pub_assigned = APIClient().get(f'/api/events/{assigned_ev.slug}/')
    pub_other = APIClient().get(f'/api/events/{other_ev.slug}/')
    assert pub_assigned.json()['hero_bg_desktop_resolved'] == desk_url
    assert pub_assigned.json()['hero_bg_mobile_resolved'] == mob_url
    assert pub_other.json()['hero_bg_desktop_resolved'] is None
    assert pub_other.json()['hero_bg_mobile_resolved'] is None

    # Coordinator cannot edit unassigned event hero backgrounds
    res_denied = coord_cli.patch(
        f'/api/admin/events/{other_ev.id}/',
        {
            'hero_bg_desktop': SimpleUploadedFile(
                'hack.png', make_test_image_bytes((99, 0, 0)), content_type='image/png'
            ),
        },
        format='multipart',
    )
    assert res_denied.status_code in (403, 404)

    # Admin can independently clear mobile hero while preserving desktop hero
    admin_cli = APIClient()
    admin_cli.force_authenticate(user=super_admin)
    res_clear = admin_cli.patch(
        f'/api/admin/events/{assigned_ev.id}/',
        {'clear_hero_bg_mobile': 'true'},
        format='multipart',
    )
    assert res_clear.status_code == 200
    assert res_clear.json()['hero_bg_desktop_resolved'] == desk_url
    assert res_clear.json()['hero_bg_mobile_resolved'] is None


@pytest.mark.django_db
def test_content_sections_cards_and_rich_text_sanitization():
    admin = User.objects.create_superuser(
        email='super_rt@filmclubrec.edu',
        password='StrongPassword!27',
    )
    cli = APIClient()
    cli.force_authenticate(user=admin)

    # Reject empty heading after stripping tags
    bad_heading = cli.post(
        '/api/admin/events/',
        {
            'official_name': 'Bad Heading Event',
            'registration_mode': 'TEAM',
            'fee_rupees': 200,
            'content_sections': [
                {
                    'id': 'sec-bad',
                    'type': 'rules',
                    'heading': '<b>   </b>',
                    'body': '',
                    'items': [],
                    'criteria': [],
                    'cards': [],
                }
            ],
        },
        format='json',
    )
    assert bad_heading.status_code == 400

    # Save valid cards (arbitrary non-% supporting values) + rich text + XSS attempt
    res = cli.post(
        '/api/admin/events/',
        {
            'official_name': 'Rich Cards Event',
            'registration_mode': 'TEAM',
            'fee_rupees': 350,
            'is_published': True,
            'description': 'Brief with <b>bold</b> & <mark>key</mark> <script>alert(1)</script>',
            'eligibility': 'Open to <u>all colleges</u> (max age < 25)',
            'content_sections': [
                {
                    'id': 'sec-1',
                    'type': 'rules',
                    'heading': '<b>Key</b> & <mark>Format</mark>',
                    'body': 'Runtime <i>max 12 mins</i> & <script>evil()</script>clean.',
                    'items': ['Rule <mark>one</mark> <img src=x onerror=alert(1)>'],
                    'criteria': [],
                    'cards': [
                        {'id': 'c1', 'title': '<b>Runtime</b> Limit', 'value': '12 mins max'},
                        {'id': 'c2', 'title': 'Screenplay & Structure', 'value': '30%'},
                        {'id': 'c3', 'title': 'Grand Prize', 'value': 'Trophy + Cash'},
                    ],
                }
            ],
        },
        format='json',
    )
    assert res.status_code == 201, res.data
    slug = res.json()['slug']

    pub = APIClient().get(f'/api/events/{slug}/').json()
    assert '<b>bold</b>' in pub['description']
    assert '<mark>key</mark>' in pub['description']
    assert '<script' not in pub['description'].lower()
    assert '<u>all colleges</u>' in pub['eligibility']
    assert '< 25' in pub['eligibility']

    sec = pub['content_sections'][0]
    assert sec['heading'] == '<b>Key</b> & <mark>Format</mark>'
    assert '<i>max 12 mins</i>' in sec['body']
    assert '<script' not in sec['body'].lower()
    assert '<img' not in sec['items'][0].lower()
    assert '<mark>one</mark>' in sec['items'][0]
    assert [c['value'] for c in sec['cards']] == ['12 mins max', '30%', 'Trophy + Cash']
    assert sec['cards'][0]['title'] == '<b>Runtime</b> Limit'
