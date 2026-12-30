from datetime import timedelta
from urllib.parse import unquote
import pytest
from django.core import mail
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import PasswordResetToken, User
from apps.audit.models import AuditLog
from apps.bookings.models import BookingMember
from apps.events.models import Event


@pytest.mark.django_db
def test_event_content_sections_validation_and_public_exposure():
    admin = User.objects.create_superuser(
        email='super_cb@filmclubrec.edu',
        password='StrongPassword!27',
        full_name='Super Admin',
    )
    cli = APIClient()
    cli.force_authenticate(user=admin)

    # Reject invalid criterion weight > 100%
    bad_resp = cli.post(
        '/api/admin/events/',
        {
            'official_name': 'Bad Rubric Event',
            'registration_mode': 'TEAM',
            'fee_rupees': 300,
            'content_sections': [
                {
                    'type': 'criteria',
                    'heading': 'Judging',
                    'body': '',
                    'items': [],
                    'criteria': [{'label': 'Cinematography', 'weight': '150%'}],
                }
            ],
        },
        format='json',
    )
    assert bad_resp.status_code == 400

    # Create valid structured sections covering all supported section types
    ok_resp = cli.post(
        '/api/admin/events/',
        {
            'official_name': 'Structured Dossier Event',
            'registration_mode': 'TEAM',
            'fee_rupees': 400,
            'min_team_size': 2,
            'max_team_size': 4,
            'is_published': True,
            'is_registration_open': True,
            'content_sections': [
                {
                    'id': 'sec-1',
                    'type': 'overview',
                    'heading': 'Event Overview',
                    'body': 'Flagship storytelling sprint.',
                    'items': [],
                    'criteria': [],
                },
                {
                    'id': 'sec-2',
                    'type': 'rounds',
                    'heading': 'Rounds & Stages',
                    'body': '',
                    'items': ['Round 1: Pitch', 'Round 2: Live Cut'],
                    'criteria': [],
                },
                {
                    'id': 'sec-3',
                    'type': 'criteria',
                    'heading': 'Scoring Rubric',
                    'body': '',
                    'items': [],
                    'criteria': [{'label': 'Direction', 'weight': '60%'}],
                },
            ],
        },
        format='json',
    )
    assert ok_resp.status_code == 201, ok_resp.data
    slug = ok_resp.json()['slug']

    pub_resp = APIClient().get(f'/api/events/{slug}/')
    assert pub_resp.status_code == 200
    sections = pub_resp.json()['content_sections']
    assert [s['type'] for s in sections] == ['overview', 'rounds', 'criteria']
    assert sections[2]['criteria'] == [{'label': 'Direction', 'weight': '60%'}]


@pytest.mark.django_db
def test_event_coordinator_assignment_scoping_and_permissions():
    super_admin = User.objects.create_user(
        email='sa@filmclubrec.edu',
        password='StrongPassword!27',
        full_name='Super Admin',
        role=User.Role.SUPER_ADMIN,
        is_verified=True,
    )
    coord_a = User.objects.create_user(
        email='coord_a@filmclubrec.edu',
        password='StrongPassword!27',
        full_name='Meera Coord',
        role=User.Role.EVENT_COORDINATOR,
        is_verified=True,
    )
    coord_b = User.objects.create_user(
        email='coord_b@filmclubrec.edu',
        password='StrongPassword!27',
        full_name='Karthik Coord',
        role=User.Role.EVENT_COORDINATOR,
        is_verified=True,
    )
    participant = User.objects.create_user(
        email='part_coord@rec.edu',
        password='StrongPassword!27',
        full_name='Student Lead',
        role=User.Role.PARTICIPANT,
        is_verified=True,
    )

    sa_cli = APIClient()
    sa_cli.force_authenticate(user=super_admin)

    # Reject non-EVENT_COORDINATOR assignment
    bad_assign = sa_cli.post(
        '/api/admin/events/',
        {
            'official_name': 'Wrong Coord Event',
            'registration_mode': 'INDIVIDUAL',
            'fee_rupees': 100,
            'assigned_coordinator_ids': [participant.id],
        },
        format='json',
    )
    assert bad_assign.status_code == 400

    # Create Event 1 assigned to coord_a, Event 2 unassigned to coord_a
    ev1 = sa_cli.post(
        '/api/admin/events/',
        {
            'official_name': 'Event Alpha',
            'registration_mode': 'INDIVIDUAL',
            'fee_rupees': 100,
            'is_published': True,
            'is_registration_open': True,
            'assigned_coordinator_ids': [coord_a.id],
        },
        format='json',
    )
    ev2 = sa_cli.post(
        '/api/admin/events/',
        {
            'official_name': 'Event Beta',
            'registration_mode': 'INDIVIDUAL',
            'fee_rupees': 100,
            'is_published': True,
            'is_registration_open': True,
            'assigned_coordinator_ids': [coord_b.id],
        },
        format='json',
    )
    assert ev1.status_code == 201 and ev2.status_code == 201
    ev1_id = ev1.json()['id']
    ev2_id = ev2.json()['id']
    assert ev1.json()['coordinators'] == ['Meera Coord']

    # /api/admin/coordinators/ returns active EVENT_COORDINATOR users only
    coords_resp = sa_cli.get('/api/admin/coordinators/')
    assert coords_resp.status_code == 200
    returned_emails = {c['email'] for c in coords_resp.json()}
    assert returned_emails == {'coord_a@filmclubrec.edu', 'coord_b@filmclubrec.edu'}

    # Booking on Event Beta must NOT be visible to coord_a
    p_cli = APIClient()
    p_cli.force_authenticate(user=participant)
    b_resp = p_cli.post(
        '/api/bookings/',
        {
            'event_slug': ev2.json()['slug'],
            'members': [
                {
                    'full_name': 'Student Lead',
                    'email': participant.email,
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

    ca_cli = APIClient()
    ca_cli.force_authenticate(user=coord_a)
    listed_ids = [e['id'] for e in ca_cli.get('/api/admin/events/').json()]
    assert listed_ids == [ev1_id]
    assert ca_cli.get(f'/api/admin/events/{ev2_id}/').status_code == 404
    bookings_res = ca_cli.get('/api/admin/bookings/').json()
    assert bookings_res['count'] == 0
    assert bookings_res['results'] == []

    # coord_a can update assigned event details & delete empty assigned event, CANNOT create, reassign, or delete unassigned event
    assert ca_cli.patch(f'/api/admin/events/{ev1_id}/', {'tagline': 'Updated Tagline'}, format='json').status_code == 200
    assert ca_cli.patch(
        f'/api/admin/events/{ev1_id}/',
        {'assigned_coordinator_ids': [coord_b.id]},
        format='json',
    ).status_code == 403
    assert ca_cli.post('/api/admin/events/', {'official_name': 'Unauthorized'}, format='json').status_code == 403
    assert ca_cli.delete(f'/api/admin/events/{ev2_id}/').status_code == 404
    assert ca_cli.delete(f'/api/admin/events/{ev1_id}/').status_code == 204


@pytest.mark.django_db
def test_password_strength_reset_link_single_use_and_session_invalidation():
    cli = APIClient()

    # Weak password rejected on signup
    weak = cli.post(
        '/api/auth/signup/',
        {
            'full_name': 'Weak Pw User',
            'email': 'weak@rec.edu',
            'phone': '9876543210',
            'password': 'password123',
        },
        format='json',
    )
    assert weak.status_code == 400

    # Valid signup returns OTP countdown metadata
    strong = cli.post(
        '/api/auth/signup/',
        {
            'full_name': 'Strong Pw User',
            'email': 'strong@rec.edu',
            'phone': '9876543210',
            'password': 'ValidUser!2027',
        },
        format='json',
    )
    assert strong.status_code == 201
    assert strong.json()['expires_in_seconds'] == 300
    assert strong.json()['resend_cooldown_seconds'] == 45

    user = User.objects.get(email='strong@rec.edu')
    user.is_verified = True
    user.save(update_fields=['is_verified'])

    # User signs in with existing session
    existing_session_cli = APIClient()
    login_resp = existing_session_cli.post(
        '/api/auth/login/',
        {'email': 'strong@rec.edu', 'password': 'ValidUser!2027'},
        format='json',
    )
    assert login_resp.status_code == 200
    assert existing_session_cli.get('/api/auth/me/').json()['authenticated'] is True

    # Unknown email request stays non-enumerating 200 OK without sending mail
    mail.outbox.clear()
    unknown_req = cli.post(
        '/api/auth/password-reset/request/',
        {'email': 'nobody@rec.edu'},
        format='json',
    )
    assert unknown_req.status_code == 200
    assert len(mail.outbox) == 0

    # Known user receives reset token link (stored hashed in DB)
    known_req = cli.post(
        '/api/auth/password-reset/request/',
        {'email': 'strong@rec.edu'},
        format='json',
    )
    assert known_req.status_code == 200
    assert len(mail.outbox) == 1
    body = mail.outbox[0].body
    assert '?reset_token=' in body
    raw_token = unquote(body.split('?reset_token=')[1].split()[0])
    token_row = PasswordResetToken.objects.get(user=user)
    assert token_row.token_hash != raw_token

    # Weak confirm password rejected without consuming token
    weak_confirm = cli.post(
        '/api/auth/password-reset/confirm/',
        {'token': raw_token, 'new_password': 'weak', 'confirm_password': 'weak'},
        format='json',
    )
    assert weak_confirm.status_code == 400

    # Mismatched confirm_password rejected
    mismatch = cli.post(
        '/api/auth/password-reset/confirm/',
        {'token': raw_token, 'new_password': 'ResetStrong!2027', 'confirm_password': 'DifferentStrong!2027'},
        format='json',
    )
    assert mismatch.status_code == 400

    # Valid confirm resets password and invalidates previous session
    ok_confirm = cli.post(
        '/api/auth/password-reset/confirm/',
        {'token': raw_token, 'new_password': 'ResetStrong!2027', 'confirm_password': 'ResetStrong!2027'},
        format='json',
    )
    assert ok_confirm.status_code == 200
    assert existing_session_cli.get('/api/auth/me/').json()['authenticated'] is False

    # Single-use: second attempt fails
    reuse = cli.post(
        '/api/auth/password-reset/confirm/',
        {'token': raw_token, 'new_password': 'AnotherStrong!2027', 'confirm_password': 'AnotherStrong!2027'},
        format='json',
    )
    assert reuse.status_code == 400

    # Expired token rejected
    _, exp_token = PasswordResetToken.issue(user=user)
    PasswordResetToken.objects.filter(user=user, consumed_at__isnull=True).update(
        expires_at=timezone.now() - timedelta(minutes=1)
    )
    exp_resp = cli.post(
        '/api/auth/password-reset/confirm/',
        {'token': exp_token, 'new_password': 'FinalStrong!2027', 'confirm_password': 'FinalStrong!2027'},
        format='json',
    )
    assert exp_resp.status_code == 400


@pytest.mark.django_db
def test_year_of_study_and_submission_url_validation():
    user = User.objects.create_user(
        email='cine@rec.edu',
        password='StrongPassword!27',
        full_name='Cine Lead',
        is_verified=True,
    )
    screening_ev = Event.objects.create(
        slug='the-marquee',
        official_name='Screening / The Marquee',
        registration_mode=Event.RegistrationMode.TEAM,
        fee_paise=50000,
        min_team_size=1,
        max_team_size=5,
        requires_submission_link=True,
        is_published=True,
        is_registration_open=True,
    )
    cli = APIClient()
    cli.force_authenticate(user=user)

    # Invalid year_of_study rejected
    bad_year = cli.post(
        '/api/bookings/',
        {
            'event_slug': screening_ev.slug,
            'team_name': 'Reel Makers',
            'submission_link': 'https://youtu.be/dQw4w9WgXcQ',
            'members': [
                {
                    'full_name': 'Cine Lead',
                    'email': 'cine@rec.edu',
                    'phone': '9876543210',
                    'college': 'REC',
                    'year_of_study': '5th Year FreeText',
                    'is_leader': True,
                }
            ],
        },
        format='json',
    )
    assert bad_year.status_code == 400

    # Invalid submission URL host rejected for Screening
    bad_url = cli.post(
        '/api/bookings/',
        {
            'event_slug': screening_ev.slug,
            'team_name': 'Reel Makers',
            'submission_link': 'https://not-youtube.example.com/video',
            'members': [
                {
                    'full_name': 'Cine Lead',
                    'email': 'cine@rec.edu',
                    'phone': '9876543210',
                    'college': 'REC',
                    'year_of_study': 'III Year',
                    'is_leader': True,
                }
            ],
        },
        format='json',
    )
    assert bad_url.status_code == 400

    # Valid Google Drive link + IV Year succeeds
    ok_resp = cli.post(
        '/api/bookings/',
        {
            'event_slug': screening_ev.slug,
            'team_name': 'Reel Makers',
            'submission_link': 'https://drive.google.com/file/d/abc123/view',
            'members': [
                {
                    'full_name': 'Cine Lead',
                    'email': 'cine@rec.edu',
                    'phone': '9876543210',
                    'college': 'REC',
                    'year_of_study': 'IV Year',
                    'is_leader': True,
                }
            ],
        },
        format='json',
    )
    assert ok_resp.status_code == 201
    member = BookingMember.objects.get(booking_id=ok_resp.json()['id'])
    assert member.year_of_study == 'IV Year'


@pytest.mark.django_db
def test_volunteer_scanner_dismiss_sequence_and_role_audit():
    volunteer = User.objects.create_user(
        email='vol_seq@filmclubrec.edu',
        password='StrongPassword!27',
        full_name='Gate Volunteer',
        role=User.Role.VOLUNTEER,
        is_verified=True,
    )
    tech_admin = User.objects.create_user(
        email='tech_audit@filmclubrec.edu',
        password='StrongPassword!27',
        full_name='Tech Admin',
        role=User.Role.TECH_ADMIN,
        is_verified=True,
    )
    lead1 = User.objects.create_user(
        email='l1_scan@rec.edu',
        password='StrongPassword!27',
        full_name='Lead One',
        is_verified=True,
    )
    lead2 = User.objects.create_user(
        email='l2_scan@rec.edu',
        password='StrongPassword!27',
        full_name='Lead Two',
        is_verified=True,
    )
    ev1 = Event.objects.create(
        slug='scan-ev-1',
        official_name='Scan Event 1',
        registration_mode=Event.RegistrationMode.INDIVIDUAL,
        fee_paise=0,
        is_published=True,
        is_registration_open=True,
    )
    ev2 = Event.objects.create(
        slug='scan-ev-2',
        official_name='Scan Event 2',
        registration_mode=Event.RegistrationMode.INDIVIDUAL,
        fee_paise=0,
        is_published=True,
        is_registration_open=True,
    )

    # Confirm 2 free bookings to obtain 2 valid QR tickets
    c1 = APIClient()
    c1.force_authenticate(user=lead1)
    b1 = c1.post(
        '/api/bookings/',
        {
            'event_slug': ev1.slug,
            'members': [{'full_name': 'Lead One', 'email': lead1.email, 'phone': '9876543211', 'college': 'REC', 'year_of_study': 'II Year', 'is_leader': True}],
        },
        format='json',
    ).json()
    t1 = c1.post('/api/payments/free-confirm/', {'booking_id': b1['id']}, format='json').json()['booking']['ticket']

    c2 = APIClient()
    c2.force_authenticate(user=lead2)
    b2 = c2.post(
        '/api/bookings/',
        {
            'event_slug': ev1.slug,
            'members': [{'full_name': 'Lead Two', 'email': lead2.email, 'phone': '9876543212', 'college': 'REC', 'year_of_study': 'I Year', 'is_leader': True}],
        },
        format='json',
    ).json()
    t2 = c2.post('/api/payments/free-confirm/', {'booking_id': b2['id']}, format='json').json()['booking']['ticket']

    v_cli = APIClient()
    v_cli.force_authenticate(user=volunteer)

    # 1. Unknown QR lookup -> 404 UNKNOWN_TOKEN
    u_look = v_cli.post('/api/checkin/lookup/', {'ticket_code': 'FF27-TKT-UNKNOWN'}, format='json')
    assert u_look.status_code == 404
    assert u_look.json()['outcome'] == 'UNKNOWN_TOKEN'

    # 2. Wrong event lookup -> INVALID_EVENT
    w_look = v_cli.post('/api/checkin/lookup/', {'qr_payload': t1['qr_payload'], 'event_slug': ev2.slug}, format='json')
    assert w_look.status_code == 200
    assert w_look.json()['outcome'] == 'INVALID_EVENT'

    # 3. Admit ticket 1 -> ADMITTED
    a1 = v_cli.post('/api/checkin/admit/', {'qr_payload': t1['qr_payload'], 'event_slug': ev1.slug}, format='json')
    assert a1.status_code == 200
    assert a1.json()['admitted'] is True

    # 4. Rescan ticket 1 -> ALREADY_USED (on lookup & admit)
    r_look = v_cli.post('/api/checkin/lookup/', {'qr_payload': t1['qr_payload'], 'event_slug': ev1.slug}, format='json')
    assert r_look.json()['outcome'] == 'ALREADY_USED'
    r_adm = v_cli.post('/api/checkin/admit/', {'qr_payload': t1['qr_payload'], 'event_slug': ev1.slug}, format='json')
    assert r_adm.status_code == 409
    assert r_adm.json()['outcome'] == 'ALREADY_USED'

    # 5. Next participant ticket 2 still admits cleanly after dismissing used scan
    a2 = v_cli.post('/api/checkin/admit/', {'qr_payload': t2['qr_payload'], 'event_slug': ev1.slug}, format='json')
    assert a2.status_code == 200
    assert a2.json()['admitted'] is True

    # 6. Role change creates AuditLog with previous and new roles
    t_cli = APIClient()
    t_cli.force_authenticate(user=tech_admin)
    rc = t_cli.patch(
        f'/api/admin/users/{lead1.id}/role/',
        {'role': User.Role.EVENT_COORDINATOR, 'reason': 'Promoted after confirmation'},
        format='json',
    )
    assert rc.status_code == 200
    audit = AuditLog.objects.filter(action='USER_ROLE_UPDATED', target_id=str(lead1.id)).latest('created_at')
    assert audit.metadata['previous_role'] == User.Role.PARTICIPANT
    assert audit.metadata['new_role'] == User.Role.EVENT_COORDINATOR


@pytest.mark.django_db
def test_coordinator_full_dashboard_scanner_finance_and_strict_isolation():
    from apps.bookings.models import Booking
    from apps.tickets.models import CheckInLog, Ticket

    super_admin = User.objects.create_user(
        email='admin_full@filmclubrec.edu',
        password='StrongPassword!27',
        full_name='Festival Admin',
        role=User.Role.SUPER_ADMIN,
        is_verified=True,
    )
    coord1 = User.objects.create_user(
        email='coord1_full@filmclubrec.edu',
        password='StrongPassword!27',
        full_name='Coordinator One',
        role=User.Role.EVENT_COORDINATOR,
        is_verified=True,
    )
    coord2 = User.objects.create_user(
        email='coord2_full@filmclubrec.edu',
        password='StrongPassword!27',
        full_name='Coordinator Two',
        role=User.Role.EVENT_COORDINATOR,
        is_verified=True,
    )
    coord_empty = User.objects.create_user(
        email='coord_none@filmclubrec.edu',
        password='StrongPassword!27',
        full_name='Unassigned Coord',
        role=User.Role.EVENT_COORDINATOR,
        is_verified=True,
    )
    volunteer = User.objects.create_user(
        email='vol_scope@filmclubrec.edu',
        password='StrongPassword!27',
        full_name='Gate Volunteer',
        role=User.Role.VOLUNTEER,
        is_verified=True,
    )
    p1 = User.objects.create_user(email='p1_scope@rec.edu', password='StrongPassword!27', is_verified=True)
    p2 = User.objects.create_user(email='p2_scope@rec.edu', password='StrongPassword!27', is_verified=True)

    ev_marquee = Event.objects.create(
        slug='screening-the-marquee',
        official_name='SCREENING / THE MARQUEE',
        short_name='Marquee',
        code='MQ',
        fee_paise=0,
        capacity=20,
        display_order=1,
        is_published=True,
        is_registration_open=True,
    )
    ev_marquee.assigned_coordinators.add(coord1, coord2)

    ev_cinewars = Event.objects.create(
        slug='cinewars-assigned',
        official_name='CINEWARS',
        short_name='Cinewars',
        code='CW',
        fee_paise=0,
        capacity=20,
        display_order=2,
        is_published=True,
        is_registration_open=True,
    )
    ev_cinewars.assigned_coordinators.add(coord1)

    ev_other = Event.objects.create(
        slug='unassigned-secret-event',
        official_name='UNASSIGNED EVENT',
        short_name='Other',
        code='OT',
        fee_paise=0,
        capacity=20,
        display_order=3,
        is_published=True,
        is_registration_open=True,
    )
    ev_other.assigned_coordinators.add(coord2)

    ev_deletable = Event.objects.create(
        slug='temp-assigned-empty',
        official_name='TEMP ASSIGNED EMPTY',
        short_name='Temp',
        code='TP',
        fee_paise=0,
        display_order=4,
        is_published=True,
        is_registration_open=True,
    )
    ev_deletable.assigned_coordinators.add(coord1)

    # Confirm free bookings on ev_marquee (₹0? test paid fee amount in summary directly after) + ev_other
    def _book_and_confirm(cli, user, ev_obj, phone_suffix):
        b = cli.post(
            '/api/bookings/',
            {
                'event_slug': ev_obj.slug,
                'team_name': f'Crew {ev_obj.code}',
                'members': [
                    {
                        'full_name': f'Lead {ev_obj.code}',
                        'email': user.email,
                        'phone': f'9876500{phone_suffix}',
                        'college': 'REC',
                        'year_of_study': 'III Year',
                        'is_leader': True,
                    }
                ],
            },
            format='json',
        ).json()
        confirmed = cli.post('/api/payments/free-confirm/', {'booking_id': b['id']}, format='json').json()['booking']
        return confirmed, confirmed['ticket']

    c_p1 = APIClient()
    c_p1.force_authenticate(user=p1)
    b_mq, t_mq = _book_and_confirm(c_p1, p1, ev_marquee, '101')
    b_cw, t_cw = _book_and_confirm(c_p1, p1, ev_cinewars, '102')

    c_p2 = APIClient()
    c_p2.force_authenticate(user=p2)
    b_ot, t_ot = _book_and_confirm(c_p2, p2, ev_other, '201')

    # Set authoritative confirmed fee amounts in DB so finance totals clearly distinguish assigned vs unassigned
    Booking.objects.filter(pk=b_mq['id']).update(amount_paise=50000)
    Booking.objects.filter(pk=b_cw['id']).update(amount_paise=30000)
    Booking.objects.filter(pk=b_ot['id']).update(amount_paise=90000)

    c1_cli = APIClient()
    c1_cli.force_authenticate(user=coord1)
    c2_cli = APIClient()
    c2_cli.force_authenticate(user=coord2)
    sa_cli = APIClient()
    sa_cli.force_authenticate(user=super_admin)

    # 1-5. Coordinator event studio scope, publish/unpublish, multi-coord, delete safeguard
    c1_events = c1_cli.get('/api/admin/events/').json()
    assert {e['slug'] for e in c1_events} == {
        'screening-the-marquee',
        'cinewars-assigned',
        'temp-assigned-empty',
    }
    assert {e['slug'] for e in c2_cli.get('/api/admin/events/').json()} == {
        'screening-the-marquee',
        'unassigned-secret-event',
    }
    assert c1_cli.get(f'/api/admin/events/{ev_other.id}/').status_code == 404
    assert c1_cli.patch(f'/api/admin/events/{ev_other.id}/', {'tagline': 'Hack'}, format='json').status_code == 404
    assert c1_cli.delete(f'/api/admin/events/{ev_other.id}/').status_code == 404

    # Both coord1 & coord2 can edit & publish/unpublish shared event ev_marquee
    unpub = c1_cli.patch(
        f'/api/admin/events/{ev_marquee.id}/',
        {'is_published': False, 'display_order': 9, 'capacity': 35},
        format='json',
    )
    assert unpub.status_code == 200
    assert unpub.json()['is_published'] is False
    assert unpub.json()['display_order'] == 9
    repub = c2_cli.patch(
        f'/api/admin/events/{ev_marquee.id}/',
        {'is_published': True},
        format='json',
    )
    assert repub.status_code == 200 and repub.json()['is_published'] is True

    # Delete safeguarded on event with bookings (409), succeeds on empty assigned event (204)
    assert c1_cli.delete(f'/api/admin/events/{ev_marquee.id}/').status_code == 409
    assert c1_cli.delete(f'/api/admin/events/{ev_deletable.id}/').status_code == 204
    assert Event.objects.filter(pk=ev_deletable.id).exists() is False

    # 6. Bookings & CSV scoped + explicit unassigned event_slug blocked with 403
    c1_bookings = c1_cli.get('/api/admin/bookings/').json()
    assert c1_bookings['count'] == 2
    assert {r['event']['slug'] for r in c1_bookings['results']} == {
        'screening-the-marquee',
        'cinewars-assigned',
    }
    assert c1_cli.get(f'/api/admin/bookings/?event_slug={ev_other.slug}').status_code == 403
    assert c1_cli.get(f'/api/admin/bookings/export.csv?event_slug={ev_other.slug}').status_code == 403

    csv_ok = c1_cli.get('/api/admin/bookings/export.csv')
    assert csv_ok.status_code == 200
    csv_text = csv_ok.content.decode('utf-8')
    assert b_mq['booking_ref'] in csv_text
    assert b_cw['booking_ref'] in csv_text
    assert b_ot['booking_ref'] not in csv_text

    # 7-8. Finance summary strictly scoped; reconciliation & refund endpoints denied
    fin_c1 = c1_cli.get('/api/admin/finance/summary/')
    assert fin_c1.status_code == 200
    assert fin_c1.json()['total_revenue_rupees'] == 800  # 500 + 300 only (excludes 900 from ev_other!)
    assert fin_c1.json()['confirmed_count'] == 2
    assert {e['slug'] for e in fin_c1.json()['events']} == {
        'screening-the-marquee',
        'cinewars-assigned',
    }
    assert c1_cli.post('/api/admin/payments/reconcile/', {}, format='json').status_code == 403
    assert c1_cli.post(f'/api/admin/bookings/{b_mq["id"]}/refund/', {'reason': 'No'}, format='json').status_code == 404
    assert c_p1.post(f'/api/bookings/{b_mq["id"]}/cancel/').status_code == 404

    # 9-11. Coordinator scanner isolation (lookup, admit, stats, recent scan logs)
    vol_cli = APIClient()
    vol_cli.force_authenticate(user=volunteer)
    # Volunteer logs a scan on unassigned event first so CheckInLog has cross-event activity
    assert vol_cli.post('/api/checkin/admit/', {'qr_payload': t_ot['qr_payload']}, format='json').status_code == 200

    # Coordinator blocked (403, zero PII!) looking up or admitting unassigned ticket (by QR or ticket_code or slug)
    bad_l1 = c1_cli.post('/api/checkin/lookup/', {'qr_payload': t_ot['qr_payload']}, format='json')
    assert bad_l1.status_code == 403
    assert 'ticket' not in bad_l1.json()
    bad_l2 = c1_cli.post(
        '/api/checkin/lookup/',
        {'ticket_code': t_ot['ticket_code'], 'event_slug': ev_other.slug},
        format='json',
    )
    assert bad_l2.status_code == 403
    bad_a1 = c1_cli.post('/api/checkin/admit/', {'qr_payload': t_ot['qr_payload']}, format='json')
    assert bad_a1.status_code == 403
    bad_a2 = c1_cli.post(
        '/api/checkin/admit/',
        {'ticket_code': t_cw['ticket_code'], 'event_slug': ev_other.slug},
        format='json',
    )
    assert bad_a2.status_code == 403

    # Coordinator CAN look up & admit tickets belonging to assigned events
    ok_l = c1_cli.post('/api/checkin/lookup/', {'ticket_code': t_mq['ticket_code']}, format='json')
    assert ok_l.status_code == 200
    assert ok_l.json()['ticket']['event_slug'] == 'screening-the-marquee'
    ok_a = c1_cli.post(
        '/api/checkin/admit/',
        {'qr_payload': t_mq['qr_payload'], 'event_slug': ev_marquee.slug},
        format='json',
    )
    assert ok_a.status_code == 200 and ok_a.json()['admitted'] is True

    # Stats & recent_logs strictly scoped for coordinator; full for Admin/Volunteer
    c1_stats = c1_cli.get('/api/checkin/stats/').json()
    assert {e['slug'] for e in c1_stats['events']} == {'screening-the-marquee', 'cinewars-assigned'}
    assert all(log['event_name'] != 'UNASSIGNED EVENT' for log in c1_stats['recent_logs'])
    assert {log['event_name'] for log in c1_stats['recent_logs']} == {'SCREENING / THE MARQUEE'}

    sa_stats = sa_cli.get('/api/checkin/stats/').json()
    assert {e['slug'] for e in sa_stats['events']} == {
        'screening-the-marquee',
        'cinewars-assigned',
        'unassigned-secret-event',
    }
    assert any(log['event_name'] == 'UNASSIGNED EVENT' for log in sa_stats['recent_logs'])

    # Coordinator with 0 assigned events sees empty stats & 0 events
    ce_cli = APIClient()
    ce_cli.force_authenticate(user=coord_empty)
    assert ce_cli.get('/api/admin/events/').json() == []
    assert ce_cli.get('/api/checkin/stats/').json() == {'events': [], 'recent_logs': []}
    assert ce_cli.get('/api/admin/finance/summary/').json()['confirmed_count'] == 0
    assert ce_cli.post('/api/checkin/lookup/', {'ticket_code': t_cw['ticket_code']}, format='json').status_code == 403

    # 12. Ticket revocation denied to coordinator EVEN FOR THEIR OWN ASSIGNED EVENT; Admin succeeds
    assert (
        c1_cli.post(
            f'/api/admin/tickets/{t_cw["id"]}/revoke/',
            {'reason': 'Coordinator cannot revoke'},
            format='json',
        ).status_code
        == 403
    )
    assert Ticket.objects.get(pk=t_cw['id']).status == Ticket.Status.ACTIVE
    assert (
        sa_cli.post(
            f'/api/admin/tickets/{t_cw["id"]}/revoke/',
            {'reason': 'Admin revocation'},
            format='json',
        ).status_code
        == 200
    )
    assert Ticket.objects.get(pk=t_cw['id']).status == Ticket.Status.REVOKED

    # 13-14. Outbox, Audit, Coordinator Directory denied to coordinators; Admin unrestricted
    assert c1_cli.get('/api/admin/outbox/').status_code == 403
    assert c1_cli.get('/api/admin/audit-logs/').status_code == 403
    assert c1_cli.get('/api/admin/coordinators/').status_code == 403

    assert sa_cli.get('/api/admin/outbox/').status_code == 200
    assert sa_cli.get('/api/admin/audit-logs/').status_code == 200
    assert sa_cli.get('/api/admin/coordinators/').status_code == 200
    assert sa_cli.get('/api/admin/finance/summary/').json()['total_revenue_rupees'] == 1700
    assert sa_cli.get('/api/admin/bookings/').json()['count'] == 3
