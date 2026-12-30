import hashlib
import hmac
import json
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import pytest
from django.db import connections
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.bookings.models import Booking
from apps.events.models import Event
from apps.notifications.models import EmailOutbox
from apps.tickets.models import CheckInLog, Ticket


@pytest.fixture
def participant_user(db):
    return User.objects.create_user(
        email='teamlead@rec.edu',
        password='StrongPassword2027!',
        full_name='Aarav Director',
        phone='9876543210',
        is_verified=True,
    )


@pytest.fixture
def other_participant(db):
    return User.objects.create_user(
        email='other@rec.edu',
        password='StrongPassword2027!',
        full_name='Meera Stranger',
        phone='9876543219',
        is_verified=True,
    )


@pytest.fixture
def volunteer_user(db):
    return User.objects.create_user(
        email='gate1@filmclubrec.edu',
        password='StrongPassword2027!',
        full_name='Gate Volunteer 1',
        phone='9876500001',
        role=User.Role.VOLUNTEER,
        is_verified=True,
    )


@pytest.fixture
def admin_user(db):
    return User.objects.create_user(
        email='admin_tkt@filmclubrec.edu',
        password='StrongPassword2027!',
        full_name='Festival Super Admin',
        phone='9876500002',
        role=User.Role.SUPER_ADMIN,
        is_verified=True,
    )


@pytest.fixture
def team_event(db):
    return Event.objects.create(
        slug='cinewars-tickets-test',
        official_name='CINEWARS',
        short_name='Cinewars',
        code='CW27',
        category='Short Film',
        registration_mode=Event.RegistrationMode.TEAM,
        fee_paise=30000,
        capacity=10,
        min_team_size=2,
        max_team_size=5,
        is_published=True,
        is_registration_open=True,
    )


@pytest.fixture
def second_event(db):
    return Event.objects.create(
        slug='maaruvedam-tickets-test',
        official_name='MAARUVEDAM',
        short_name='Maaruvedam',
        code='MV27',
        category='Mono-Acting',
        registration_mode=Event.RegistrationMode.INDIVIDUAL,
        fee_paise=0,
        capacity=10,
        is_published=True,
        is_registration_open=True,
    )


def _sign_checkout(order_id: str, payment_id: str, secret: str) -> str:
    return hmac.new(
        secret.encode('utf-8'),
        f'{order_id}|{payment_id}'.encode('utf-8'),
        hashlib.sha256,
    ).hexdigest()


@pytest.mark.django_db
def test_confirmation_issues_single_opaque_team_qr_and_blocks_non_owner(
    settings, participant_user, other_participant, team_event
):
    settings.RAZORPAY_KEY_ID = 'rzp_test_local_unit'
    settings.RAZORPAY_KEY_SECRET = 'test_secret_123456'

    client = APIClient()
    client.force_authenticate(user=participant_user)

    booking_resp = client.post(
        '/api/bookings/',
        {
            'event_slug': team_event.slug,
            'team_name': 'Celluloid Crew',
            'members': [
                {
                    'full_name': 'Aarav Director',
                    'email': participant_user.email,
                    'phone': '9876543210',
                    'college': 'REC',
                    'year_of_study': 'III Year',
                    'is_leader': True,
                },
                {
                    'full_name': 'Karthik DOP',
                    'email': 'karthik@rec.edu',
                    'phone': '9876543211',
                    'college': 'REC',
                    'year_of_study': 'II Year',
                    'is_leader': False,
                },
            ],
        },
        format='json',
    )
    assert booking_resp.status_code == 201
    booking_data = booking_resp.json()
    assert booking_data['ticket'] is None

    with patch('apps.payments.services.create_razorpay_order') as mock_create:
        mock_create.return_value = {'id': 'order_TKT_1', 'amount': 30000, 'currency': 'INR'}
        client.post('/api/payments/orders/', {'booking_id': booking_data['id']}, format='json')

    sig = _sign_checkout('order_TKT_1', 'pay_TKT_1', settings.RAZORPAY_KEY_SECRET)
    verify_resp = client.post(
        '/api/payments/verify/',
        {
            'razorpay_order_id': 'order_TKT_1',
            'razorpay_payment_id': 'pay_TKT_1',
            'razorpay_signature': sig,
        },
        format='json',
    )
    assert verify_resp.status_code == 200
    confirmed = verify_resp.json()['booking']
    assert confirmed['status'] == Booking.Status.CONFIRMED

    # Strictly one opaque QR ticket issued for the entire team booking
    assert Ticket.objects.filter(booking_id=booking_data['id']).count() == 1
    ticket = confirmed['ticket']
    assert ticket is not None
    assert ticket['status'] == Ticket.Status.ACTIVE
    assert ticket['ticket_code'].startswith('FF27-TKT-')
    assert ticket['qr_payload'].startswith('FF27.')
    assert participant_user.email not in ticket['qr_payload']
    assert '9876543210' not in ticket['qr_payload']

    # Non-owner cannot fetch someone else's ticket
    other_client = APIClient()
    other_client.force_authenticate(user=other_participant)
    steal_resp = other_client.get(f'/api/tickets/by-booking/{booking_data["id"]}/')
    assert steal_resp.status_code == 404


@pytest.mark.django_db(transaction=True)
def test_volunteer_atomic_checkin_blocks_double_scan_wrong_gate_and_revoked(
    participant_user, volunteer_user, admin_user, team_event, second_event
):
    # Participant cannot access check-in scanner endpoints
    p_client = APIClient()
    p_client.force_authenticate(user=participant_user)
    free_resp = p_client.post(
        '/api/bookings/',
        {
            'event_slug': second_event.slug,
            'members': [
                {
                    'full_name': 'Aarav Director',
                    'email': participant_user.email,
                    'phone': '9876543210',
                    'college': 'REC',
                    'year_of_study': 'III Year',
                    'is_leader': True,
                }
            ],
        },
        format='json',
    )
    assert free_resp.status_code == 201
    booking_id = free_resp.json()['id']

    confirm_resp = p_client.post('/api/payments/free-confirm/', {'booking_id': booking_id}, format='json')
    assert confirm_resp.status_code == 200
    ticket_payload = confirm_resp.json()['booking']['ticket']
    qr_payload = ticket_payload['qr_payload']

    forbidden_scan = p_client.post('/api/checkin/admit/', {'qr_payload': qr_payload}, format='json')
    assert forbidden_scan.status_code == 403

    v_client = APIClient()
    v_client.force_authenticate(user=volunteer_user)

    # Wrong event gate check
    wrong_gate = v_client.post(
        '/api/checkin/admit/',
        {'qr_payload': qr_payload, 'event_slug': team_event.slug},
        format='json',
    )
    assert wrong_gate.status_code == 400
    assert wrong_gate.json()['outcome'] == CheckInLog.Outcome.INVALID_EVENT

    # Forged QR rejected
    forged = v_client.post(
        '/api/checkin/admit/',
        {'qr_payload': 'FF27.FF27-TKT-000000.tampered'},
        format='json',
    )
    assert forged.status_code == 404
    assert forged.json()['outcome'] == CheckInLog.Outcome.UNKNOWN_TOKEN

    # Concurrent double scan at two volunteer gates: strictly 1 ADMITTED (200) and 1 ALREADY_USED (409)
    def _scan():
        connections.close_all()
        try:
            cli = APIClient()
            cli.force_authenticate(user=volunteer_user)
            res = cli.post(
                '/api/checkin/admit/',
                {'qr_payload': qr_payload, 'event_slug': second_event.slug},
                format='json',
            )
            return res.status_code, res.json()['outcome']
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_scan)
        f2 = pool.submit(_scan)
        results = sorted([f1.result(), f2.result()])

    assert results == [(200, CheckInLog.Outcome.ADMITTED), (409, CheckInLog.Outcome.ALREADY_USED)]
    assert Ticket.objects.get(pk=ticket_payload['id']).status == Ticket.Status.USED
    assert AuditLog.objects.filter(action='TICKET_CHECKED_IN', target_id=ticket_payload['id']).count() == 1

    # Stats endpoint shows 1 confirmed, 1 checked in
    stats_resp = v_client.get('/api/checkin/stats/')
    assert stats_resp.status_code == 200
    ev_row = next(r for r in stats_resp.json()['events'] if r['slug'] == second_event.slug)
    assert ev_row['confirmed_bookings'] == 1
    assert ev_row['checked_in_tickets'] == 1
    assert ev_row['remaining'] == 0

    # Admin revoke blocks an active ticket cleanly
    ticket_obj = Ticket.objects.get(pk=ticket_payload['id'])
    ticket_obj.status = Ticket.Status.ACTIVE
    ticket_obj.save(update_fields=['status'])

    a_client = APIClient()
    a_client.force_authenticate(user=admin_user)
    rev_resp = a_client.post(
        f'/api/admin/tickets/{ticket_obj.id}/revoke/',
        {'reason': 'Duplicate entry rule breach'},
        format='json',
    )
    assert rev_resp.status_code == 200
    assert rev_resp.json()['status'] == Ticket.Status.REVOKED

    blocked_after_revoke = v_client.post(
        '/api/checkin/admit/',
        {'ticket_code': ticket_obj.ticket_code},
        format='json',
    )
    assert blocked_after_revoke.status_code == 409
    assert blocked_after_revoke.json()['outcome'] == CheckInLog.Outcome.REVOKED


@pytest.mark.django_db(transaction=True)
def test_team_admit_all_individual_admit_one_checkin_logs_role_split_and_brevo_email(
    settings, participant_user, other_participant, volunteer_user, team_event, second_event
):
    settings.RAZORPAY_KEY_ID = 'rzp_test_local_unit'
    settings.RAZORPAY_KEY_SECRET = 'test_secret_123456'
    settings.EMAIL_PROVIDER = 'brevo'
    settings.EMAIL_PROVIDER_API_KEY = 'xkeysib-test-unit-only'
    settings.DEFAULT_FROM_EMAIL = 'Film Club REC <fest@filmclubrec.edu>'

    team_event.time_slot_label = '10:00 AM — 01:00 PM'
    team_event.venue = 'Main Auditorium'
    team_event.save(update_fields=['time_slot_label', 'venue'])

    # Finance admin must NOT have volunteer gate scanner privileges
    finance_user = User.objects.create_user(
        email='fin_gate_test@filmclubrec.edu',
        password='StrongPassword2027!',
        full_name='Finance User',
        role=User.Role.FINANCE_ADMIN,
        is_verified=True,
    )

    p_cli = APIClient()
    p_cli.force_authenticate(user=participant_user)
    team_resp = p_cli.post(
        '/api/bookings/',
        {
            'event_slug': team_event.slug,
            'team_name': 'Neon Reels',
            'members': [
                {
                    'full_name': 'Aarav Director',
                    'email': participant_user.email,
                    'phone': '9876543210',
                    'college': 'REC',
                    'year_of_study': 'III Year',
                    'is_leader': True,
                },
                {
                    'full_name': 'Karthik DOP',
                    'email': 'karthik@rec.edu',
                    'phone': '9876543211',
                    'college': 'REC',
                    'year_of_study': 'II Year',
                    'is_leader': False,
                },
            ],
        },
        format='json',
    )
    assert team_resp.status_code == 201
    team_booking_id = team_resp.json()['id']
    team_ref = team_resp.json()['booking_ref']

    with patch('apps.payments.services.create_razorpay_order') as mock_create:
        mock_create.return_value = {'id': 'order_BREVO_TEAM', 'amount': 30000, 'currency': 'INR'}
        p_cli.post('/api/payments/orders/', {'booking_id': team_booking_id}, format='json')

    sig = _sign_checkout('order_BREVO_TEAM', 'pay_BREVO_TEAM', settings.RAZORPAY_KEY_SECRET)
    with patch('apps.notifications.services._post_json') as mock_brevo_post:
        mock_brevo_post.return_value = {'messageId': '<brevo-team-msg-1>'}
        ver_resp = p_cli.post(
            '/api/payments/verify/',
            {
                'razorpay_order_id': 'order_BREVO_TEAM',
                'razorpay_payment_id': 'pay_BREVO_TEAM',
                'razorpay_signature': sig,
            },
            format='json',
        )
    assert ver_resp.status_code == 200
    team_ticket = ver_resp.json()['booking']['ticket']
    assert Ticket.objects.filter(booking_id=team_booking_id).count() == 1
    assert 'Aarav' not in team_ticket['qr_payload']
    assert 'Neon' not in team_ticket['qr_payload']

    # Verify Brevo email payload contains accurate event, booking, ticket, schedule, and roster
    assert mock_brevo_post.call_count == 1
    brevo_payload = mock_brevo_post.call_args.kwargs['payload']
    assert brevo_payload['to'] == [{'email': participant_user.email}]
    assert team_event.official_name in brevo_payload['subject']
    assert team_ref in brevo_payload['subject']
    body_text = brevo_payload['textContent']
    assert team_ticket['ticket_code'] in body_text
    assert 'Admits 2 delegate(s)' in body_text
    assert '10:00 AM — 01:00 PM | Main Auditorium' in body_text
    assert 'Karthik DOP (REC)' in body_text
    assert 'xkeysib-' not in body_text
    assert EmailOutbox.objects.get(booking_id=team_booking_id, template_key='BOOKING_CONFIRMED').status == EmailOutbox.Status.SENT

    # Volunteer role separation checks
    v_cli = APIClient()
    v_cli.force_authenticate(user=volunteer_user)
    assert v_cli.post(f'/api/admin/tickets/{team_ticket["id"]}/revoke/', {}, format='json').status_code == 403
    assert v_cli.get('/api/admin/events/').status_code == 403

    fin_cli = APIClient()
    fin_cli.force_authenticate(user=finance_user)
    assert fin_cli.post('/api/checkin/lookup/', {'qr_payload': team_ticket['qr_payload']}, format='json').status_code == 403
    assert fin_cli.post('/api/checkin/admit/', {'qr_payload': team_ticket['qr_payload']}, format='json').status_code == 403
    assert fin_cli.get('/api/checkin/stats/').status_code == 403

    # Unknown gate filter must be rejected (never silently bypass gate validation)
    bad_gate_lookup = v_cli.post(
        '/api/checkin/lookup/',
        {'qr_payload': team_ticket['qr_payload'], 'event_slug': 'non-existent-gate'},
        format='json',
    )
    assert bad_gate_lookup.status_code == 404
    assert bad_gate_lookup.json()['outcome'] == CheckInLog.Outcome.INVALID_EVENT

    bad_gate_admit = v_cli.post(
        '/api/checkin/admit/',
        {'qr_payload': team_ticket['qr_payload'], 'event_slug': 'non-existent-gate'},
        format='json',
    )
    assert bad_gate_admit.status_code == 400
    assert bad_gate_admit.json()['outcome'] == CheckInLog.Outcome.INVALID_EVENT
    assert Ticket.objects.get(pk=team_ticket['id']).status == Ticket.Status.ACTIVE

    # Single scan admits entire team of 2 atomically and logs volunteer, booking, event, and timestamp
    admit_team = v_cli.post(
        '/api/checkin/admit/',
        {'qr_payload': team_ticket['qr_payload'], 'event_slug': team_event.slug},
        format='json',
    )
    assert admit_team.status_code == 200
    assert admit_team.json()['admitted'] is True
    assert admit_team.json()['ticket']['admit_count'] == 2
    assert admit_team.json()['ticket']['booking_type'] == 'TEAM'

    log_entry = CheckInLog.objects.get(ticket_id=team_ticket['id'], outcome=CheckInLog.Outcome.ADMITTED)
    assert log_entry.scanner_id == volunteer_user.id
    assert log_entry.event_filter_id == team_event.id
    assert log_entry.ticket.booking.booking_ref == team_ref
    assert log_entry.created_at is not None

    t_db = Ticket.objects.get(pk=team_ticket['id'])
    assert t_db.checked_in_by_id == volunteer_user.id
    assert t_db.checked_in_at is not None

    # Individual booking admits strictly 1 participant
    ind_cli = APIClient()
    ind_cli.force_authenticate(user=other_participant)
    ind_b = ind_cli.post(
        '/api/bookings/',
        {
            'event_slug': second_event.slug,
            'members': [
                {
                    'full_name': 'Meera Solo',
                    'email': other_participant.email,
                    'phone': '9876543219',
                    'college': 'REC',
                    'year_of_study': 'III Year',
                    'is_leader': True,
                }
            ],
        },
        format='json',
    )
    ind_id = ind_b.json()['id']
    with patch('apps.notifications.services._post_json') as mock_brevo_ind:
        mock_brevo_ind.return_value = {'messageId': '<brevo-ind-msg-1>'}
        ind_conf = ind_cli.post('/api/payments/free-confirm/', {'booking_id': ind_id}, format='json')
    assert ind_conf.status_code == 200
    ind_ticket = ind_conf.json()['booking']['ticket']
    assert 'Admits 1 delegate(s)' in mock_brevo_ind.call_args.kwargs['payload']['textContent']

    ind_admit = v_cli.post(
        '/api/checkin/admit/',
        {'qr_payload': ind_ticket['qr_payload'], 'event_slug': second_event.slug},
        format='json',
    )
    assert ind_admit.status_code == 200
    assert ind_admit.json()['ticket']['booking_type'] == 'INDIVIDUAL'
    assert ind_admit.json()['ticket']['admit_count'] == 1


@pytest.mark.django_db(transaction=True)
def test_single_snapshot_checkin_stats_concurrent_admissions_and_published_scope(
    volunteer_user, team_event, second_event
):
    from concurrent.futures import ThreadPoolExecutor
    from django.db import connections
    from apps.bookings.models import Booking, BookingMember
    from apps.events.models import Event
    from apps.tickets.services import get_checkin_stats, issue_ticket_for_booking

    unpublished = Event.objects.create(
        slug='secret-checkin-unpublished',
        official_name='SECRET EVENT',
        short_name='Secret',
        code='SEC',
        category='Internal',
        is_published=False,
    )

    u1 = User.objects.create_user(email='chk1@rec.edu', password='StrongPassword2027!', is_verified=True)
    u2 = User.objects.create_user(email='chk2@rec.edu', password='StrongPassword2027!', is_verified=True)
    u3 = User.objects.create_user(email='chk3@rec.edu', password='StrongPassword2027!', is_verified=True)

    # Team booking (3 members), individual booking (1), legacy 0-member confirmed team booking (1 fallback)
    b_team = Booking.objects.create(
        event=team_event,
        leader=u1,
        booking_ref='CHK-T1',
        booking_type=Event.RegistrationMode.TEAM,
        status=Booking.Status.CONFIRMED,
        amount_paise=30000,
    )
    BookingMember.objects.bulk_create([
        BookingMember(booking=b_team, full_name=f'TM{i}', email=f'tm{i}@rec.edu', phone=f'977777770{i}', college='REC', year_of_study='II Year', is_leader=(i == 0))
        for i in range(3)
    ])
    t_team = issue_ticket_for_booking(b_team)

    b_ind = Booking.objects.create(
        event=second_event,
        leader=u2,
        booking_ref='CHK-I1',
        booking_type=Event.RegistrationMode.INDIVIDUAL,
        status=Booking.Status.CONFIRMED,
        amount_paise=0,
    )
    t_ind = issue_ticket_for_booking(b_ind)

    b_legacy = Booking.objects.create(
        event=team_event,
        leader=u3,
        booking_ref='CHK-LEG',
        booking_type=Event.RegistrationMode.TEAM,
        status=Booking.Status.CONFIRMED,
        amount_paise=30000,
    )
    issue_ticket_for_booking(b_legacy)

    def _admit_qr(qr: str):
        connections.close_all()
        try:
            cli = APIClient()
            cli.force_authenticate(user=volunteer_user)
            return cli.post('/api/checkin/admit/', {'qr_payload': qr}, format='json').status_code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_t = pool.submit(_admit_qr, t_team.qr_payload)
        f_i = pool.submit(_admit_qr, t_ind.qr_payload)
        assert sorted([f_t.result(), f_i.result()]) == [200, 200]

    stats = get_checkin_stats()
    slugs = [row['slug'] for row in stats['events']]
    assert unpublished.slug not in slugs

    by_slug = {row['slug']: row for row in stats['events']}
    assert by_slug[team_event.slug]['confirmed_bookings'] == 2
    assert by_slug[team_event.slug]['checked_in_tickets'] == 1
    assert by_slug[team_event.slug]['remaining'] == 1
    assert by_slug[team_event.slug]['confirmed_participants'] == 4  # 3 + 1 legacy fallback
    assert by_slug[team_event.slug]['checked_in_participants'] == 3

    assert by_slug[second_event.slug]['confirmed_bookings'] == 1
    assert by_slug[second_event.slug]['checked_in_tickets'] == 1
    assert by_slug[second_event.slug]['confirmed_participants'] == 1
    assert by_slug[second_event.slug]['checked_in_participants'] == 1