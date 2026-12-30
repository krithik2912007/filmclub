import hashlib
import hmac
from unittest.mock import patch

import pytest
from rest_framework.test import APIClient

from apps.accounts.models import OTPChallenge, User
from apps.audit.models import AuditLog
from apps.bookings.models import Booking
from apps.events.models import Event
from apps.notifications.models import EmailOutbox
from apps.notifications.services import _send_via_provider, flush_email_outbox
from apps.payments.models import Payment
from apps.tickets.models import Ticket


def _sign_checkout(order_id: str, payment_id: str, secret: str) -> str:
    return hmac.new(
        secret.encode('utf-8'),
        f'{order_id}|{payment_id}'.encode('utf-8'),
        hashlib.sha256,
    ).hexdigest()


@pytest.fixture
def roles_bundle(db):
    return {
        'participant': User.objects.create_user(
            email='student@rec.edu',
            password='StrongPassword2027!',
            full_name='=FORMULA_NAME',
            phone='9876543210',
            role=User.Role.PARTICIPANT,
            is_verified=True,
        ),
        'volunteer': User.objects.create_user(
            email='vol@filmclubrec.edu',
            password='StrongPassword2027!',
            full_name='Gate Vol',
            role=User.Role.VOLUNTEER,
            is_verified=True,
        ),
        'coordinator': User.objects.create_user(
            email='coord@filmclubrec.edu',
            password='StrongPassword2027!',
            full_name='Coord User',
            role=User.Role.EVENT_COORDINATOR,
            is_verified=True,
        ),
        'finance': User.objects.create_user(
            email='fin@filmclubrec.edu',
            password='StrongPassword2027!',
            full_name='Finance User',
            role=User.Role.FINANCE_ADMIN,
            is_verified=True,
        ),
        'tech': User.objects.create_user(
            email='tech@filmclubrec.edu',
            password='StrongPassword2027!',
            full_name='Tech Admin',
            role=User.Role.TECH_ADMIN,
            is_verified=True,
        ),
    }


@pytest.fixture
def sample_event(db):
    return Event.objects.create(
        slug='cine-quiz-phase5',
        official_name='CINE QUEST',
        short_name='Cine Quest',
        code='CQ27',
        category='Trivia',
        registration_mode=Event.RegistrationMode.TEAM,
        fee_paise=20000,
        capacity=20,
        min_team_size=1,
        max_team_size=3,
        is_published=True,
        is_registration_open=True,
    )


@pytest.mark.django_db(transaction=True)
def test_outbox_delivery_retry_flush_and_otp_redaction(settings, roles_bundle, sample_event):
    settings.RAZORPAY_KEY_ID = 'rzp_test_local_unit'
    settings.RAZORPAY_KEY_SECRET = 'test_secret_123456'
    sample_event.assigned_coordinators.add(roles_bundle['coordinator'])

    anon = APIClient()
    otp_resp = anon.post(
        '/api/auth/otp/send/',
        {'email': roles_bundle['participant'].email, 'purpose': OTPChallenge.Purpose.LOGIN_OTP},
        format='json',
    )
    assert otp_resp.status_code == 200
    otp_outbox = EmailOutbox.objects.filter(
        recipient_email=roles_bundle['participant'].email,
        template_key=OTPChallenge.Purpose.LOGIN_OTP,
    ).first()
    assert otp_outbox is not None
    assert otp_outbox.status == EmailOutbox.Status.SENT
    assert 'redacted' in otp_outbox.body_text.lower()

    # Confirmation email failure leaves FAILED outbox entry without blocking confirmation, then flush sends it
    p_cli = APIClient()
    p_cli.force_authenticate(user=roles_bundle['participant'])
    b_resp = p_cli.post(
        '/api/bookings/',
        {
            'event_slug': sample_event.slug,
            'team_name': '+MALICIOUS_TEAM',
            'members': [
                {
                    'full_name': '=MALICIOUS_NAME',
                    'email': roles_bundle['participant'].email,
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
    booking_id = b_resp.json()['id']

    with patch('apps.payments.services.create_razorpay_order') as mock_create:
        mock_create.return_value = {'id': 'order_P5_1', 'amount': 20000, 'currency': 'INR'}
        p_cli.post('/api/payments/orders/', {'booking_id': booking_id}, format='json')

    sig = _sign_checkout('order_P5_1', 'pay_P5_1', settings.RAZORPAY_KEY_SECRET)
    with patch('apps.notifications.services._send_via_provider', side_effect=RuntimeError('SMTP timeout')):
        ver_resp = p_cli.post(
            '/api/payments/verify/',
            {
                'razorpay_order_id': 'order_P5_1',
                'razorpay_payment_id': 'pay_P5_1',
                'razorpay_signature': sig,
            },
            format='json',
        )
    assert ver_resp.status_code == 200
    assert Booking.objects.get(pk=booking_id).status == Booking.Status.CONFIRMED

    conf_email = EmailOutbox.objects.get(booking_id=booking_id, template_key='BOOKING_CONFIRMED')
    assert conf_email.status == EmailOutbox.Status.FAILED
    assert 'SMTP timeout' in conf_email.last_error

    # Retry flush via Tech Admin API succeeds when provider recovers
    tech_cli = APIClient()
    tech_cli.force_authenticate(user=roles_bundle['tech'])
    flush_resp = tech_cli.post('/api/admin/outbox/flush/', {}, format='json')
    assert flush_resp.status_code == 200
    assert flush_resp.json()['sent'] >= 1
    conf_email.refresh_from_db()
    assert conf_email.status == EmailOutbox.Status.SENT


@pytest.mark.django_db
def test_role_separation_no_refunds_ticket_revocation_and_safe_csv(
    settings, roles_bundle, sample_event
):
    settings.RAZORPAY_KEY_ID = 'rzp_test_local_unit'
    settings.RAZORPAY_KEY_SECRET = 'test_secret_123456'
    sample_event.assigned_coordinators.add(roles_bundle['coordinator'])

    p_cli = APIClient()
    p_cli.force_authenticate(user=roles_bundle['participant'])
    b_resp = p_cli.post(
        '/api/bookings/',
        {
            'event_slug': sample_event.slug,
            'team_name': '=cmd|calc',
            'members': [
                {
                    'full_name': '+Malicious User',
                    'email': roles_bundle['participant'].email,
                    'phone': '9876543210',
                    'college': 'REC',
                    'year_of_study': 'III Year',
                    'is_leader': True,
                }
            ],
        },
        format='json',
    )
    booking_id = b_resp.json()['id']

    with patch('apps.payments.services.create_razorpay_order') as mock_create:
        mock_create.return_value = {'id': 'order_P5_REF', 'amount': 20000, 'currency': 'INR'}
        p_cli.post('/api/payments/orders/', {'booking_id': booking_id}, format='json')

    sig = _sign_checkout('order_P5_REF', 'pay_P5_REF', settings.RAZORPAY_KEY_SECRET)
    p_cli.post(
        '/api/payments/verify/',
        {
            'razorpay_order_id': 'order_P5_REF',
            'razorpay_payment_id': 'pay_P5_REF',
            'razorpay_signature': sig,
        },
        format='json',
    )
    ticket = Ticket.objects.get(booking_id=booking_id)

    # Volunteer is blocked from Admin bookings, finance, and ticket revocation
    vol_cli = APIClient()
    vol_cli.force_authenticate(user=roles_bundle['volunteer'])
    assert vol_cli.get('/api/admin/bookings/').status_code == 403
    assert vol_cli.get('/api/admin/finance/summary/').status_code == 403
    assert (
        vol_cli.post(
            f'/api/admin/tickets/{ticket.id}/revoke/',
            {'reason': 'Volunteer cannot revoke'},
            format='json',
        ).status_code
        == 403
    )

    # Event Coordinator can view bookings & export sanitized CSV, CANNOT revoke/refund via removed endpoint or edit roles
    coord_cli = APIClient()
    coord_cli.force_authenticate(user=roles_bundle['coordinator'])
    assert coord_cli.get('/api/admin/bookings/').status_code == 200
    assert (
        coord_cli.post(
            f'/api/admin/bookings/{booking_id}/refund/',
            {'reason': 'Coordinator attempt'},
            format='json',
        ).status_code
        == 404
    )
    assert (
        coord_cli.patch(
            f'/api/admin/users/{roles_bundle["volunteer"].id}/role/',
            {'role': User.Role.SUPER_ADMIN},
            format='json',
        ).status_code
        == 403
    )

    csv_resp = coord_cli.get('/api/admin/bookings/export.csv')
    assert csv_resp.status_code == 200
    csv_body = csv_resp.content.decode('utf-8')
    assert "'=cmd|calc" in csv_body
    assert "'+Malicious User" in csv_body

    # Finance Admin cannot create events or change roles, CAN inspect finance, CANNOT trigger removed refund endpoint
    fin_cli = APIClient()
    fin_cli.force_authenticate(user=roles_bundle['finance'])
    assert (
        fin_cli.post('/api/admin/events/', {'official_name': 'HACK'}, format='json').status_code
        == 403
    )
    fin_summary = fin_cli.get('/api/admin/finance/summary/')
    assert fin_summary.status_code == 200
    assert fin_summary.json()['total_revenue_rupees'] == 200
    assert 'refunded_count' not in fin_summary.json()
    assert fin_summary.json()['uncertain_count'] == 0
    assert fin_summary.json()['manual_review_count'] == 0

    assert (
        fin_cli.post(
            f'/api/admin/bookings/{booking_id}/refund/',
            {'reason': 'Policy check'},
            format='json',
        ).status_code
        == 404
    )

    # Admin ticket revocation MUST still work independently of removed refund functionality
    tech_cli = APIClient()
    tech_cli.force_authenticate(user=roles_bundle['tech'])
    revoke_ok = tech_cli.post(
        f'/api/admin/tickets/{ticket.id}/revoke/',
        {'reason': 'Organizer disqualified duplicate entry'},
        format='json',
    )
    assert revoke_ok.status_code == 200
    assert revoke_ok.json()['status'] == Ticket.Status.REVOKED
    assert AuditLog.objects.filter(action='TICKET_REVOKED', target_id=str(ticket.id)).exists()
    admit_revoked = vol_cli.post(
        '/api/checkin/admit/',
        {'qr_payload': ticket.qr_payload, 'event_slug': sample_event.slug},
        format='json',
    )
    assert admit_revoked.status_code == 409
    assert admit_revoked.json()['outcome'] == 'REVOKED'

    # Tech Admin can promote/update roles and cannot self-demote
    role_ok = tech_cli.patch(
        f'/api/admin/users/{roles_bundle["participant"].id}/role/',
        {'role': User.Role.VOLUNTEER, 'reason': 'Assigned to gate 2'},
        format='json',
    )
    assert role_ok.status_code == 200
    assert role_ok.json()['role'] == User.Role.VOLUNTEER
    assert AuditLog.objects.filter(action='USER_ROLE_UPDATED', target_id=str(roles_bundle['participant'].id)).exists()

    self_demote = tech_cli.patch(
        f'/api/admin/users/{roles_bundle["tech"].id}/role/',
        {'role': User.Role.PARTICIPANT},
        format='json',
    )
    assert self_demote.status_code == 400


def test_brevo_provider_payload_validation_and_delivery(settings):
    settings.EMAIL_PROVIDER = 'brevo'
    settings.EMAIL_PROVIDER_API_KEY = 'replace_with_api_key'
    settings.DEFAULT_FROM_EMAIL = 'noreply@example.com'

    with pytest.raises(RuntimeError, match='EMAIL_PROVIDER_API_KEY is not configured for Brevo'):
        _send_via_provider(recipient_email='user@rec.edu', subject='Hi', body_text='Body')

    settings.EMAIL_PROVIDER_API_KEY = 'xkeysib-test-unit-only'
    with pytest.raises(RuntimeError, match='verified Brevo sender'):
        _send_via_provider(recipient_email='user@rec.edu', subject='Hi', body_text='Body')

    settings.DEFAULT_FROM_EMAIL = 'Film Club REC <fest@filmclubrec.edu>'
    with patch('apps.notifications.services._post_json') as mock_post:
        mock_post.return_value = {'messageId': '<2027.brevo@smtp-relay>'}
        msg_id = _send_via_provider(
            recipient_email='student@rec.edu',
            subject='FILM FEST 2027 OTP',
            body_text='Your code is 123456',
        )

    assert msg_id == '<2027.brevo@smtp-relay>'
    call_kwargs = mock_post.call_args.kwargs
    assert call_kwargs['url'] == 'https://api.brevo.com/v3/smtp/email'
    assert call_kwargs['headers']['api-key'] == 'xkeysib-test-unit-only'
    assert call_kwargs['payload']['sender'] == {
        'name': 'Film Club REC',
        'email': 'fest@filmclubrec.edu',
    }
    assert call_kwargs['payload']['to'] == [{'email': 'student@rec.edu'}]


def test_email_allowed_recipients_blocks_unlisted_preview_addresses(settings):
    settings.EMAIL_PROVIDER = 'brevo'
    settings.EMAIL_PROVIDER_API_KEY = 'xkeysib-test-unit-only'
    settings.DEFAULT_FROM_EMAIL = 'REC Film Fest 2027 <fest@filmclubrec.edu>'
    settings.EMAIL_ALLOWED_RECIPIENTS = ['tester@rajalakshmi.edu.in', '@preview.example.com']

    with patch('apps.notifications.services._post_json') as mock_post:
        with pytest.raises(RuntimeError, match='EMAIL_ALLOWED_RECIPIENTS'):
            _send_via_provider(
                recipient_email='real.participant@gmail.com',
                subject='Test',
                body_text='Body',
            )
        mock_post.assert_not_called()

        mock_post.return_value = {'messageId': '<preview.ok@brevo>'}
        msg_id = _send_via_provider(
            recipient_email='tester@rajalakshmi.edu.in',
            subject='Test',
            body_text='Body',
        )
        assert msg_id == '<preview.ok@brevo>'

        msg_id_domain = _send_via_provider(
            recipient_email='qa@preview.example.com',
            subject='Test',
            body_text='Body',
        )
        assert msg_id_domain == '<preview.ok@brevo>'


@pytest.mark.django_db(transaction=True)
def test_outbox_encrypts_sensitive_content_recovers_leases_and_dedupes(settings, sample_event, roles_bundle):
    from datetime import timedelta
    from django.utils import timezone
    from apps.accounts.views import send_otp_email, send_password_reset_link_email
    from apps.notifications.services import enqueue_email

    settings.EMAIL_PROVIDER = 'console'
    settings.EMAIL_ASYNC_DISPATCH_ONLY = True

    send_otp_email(email='otp@rec.edu', raw_code='987654', purpose='LOGIN_OTP')
    send_password_reset_link_email(email='reset@rec.edu', raw_token='super-secret-reset-token-12345')

    otp_row = EmailOutbox.objects.get(recipient_email='otp@rec.edu', template_key='LOGIN_OTP')
    reset_row = EmailOutbox.objects.get(recipient_email='reset@rec.edu', template_key='PASSWORD_RESET_LINK')
    assert '987654' not in otp_row.body_text
    assert '987654' not in otp_row.encrypted_body
    assert 'super-secret-reset-token-12345' not in reset_row.body_text
    assert 'super-secret-reset-token-12345' not in reset_row.encrypted_body
    assert otp_row.encrypted_body != ''

    # Delivery purges encrypted ciphertext immediately
    stats = flush_email_outbox()
    assert stats['sent'] == 2
    otp_row.refresh_from_db()
    reset_row.refresh_from_db()
    assert otp_row.status == EmailOutbox.Status.SENT
    assert otp_row.encrypted_body == ''
    assert reset_row.encrypted_body == ''

    # Expired lease recovery + deduplication check
    stale_row = enqueue_email(
        recipient_email='lease@rec.edu',
        subject='Lease Test',
        body_text='Body',
        template_key='GENERIC',
        dedupe_key='DEDUPE:TEST:1',
    )
    dup_row = enqueue_email(
        recipient_email='lease@rec.edu',
        subject='Lease Test',
        body_text='Body',
        template_key='GENERIC',
        dedupe_key='DEDUPE:TEST:1',
    )
    assert dup_row.id == stale_row.id

    EmailOutbox.objects.filter(pk=stale_row.pk).update(
        status=EmailOutbox.Status.PROCESSING,
        locked_until=timezone.now() - timedelta(minutes=2),
        locked_by='dead-worker',
    )
    recovered = flush_email_outbox()
    assert recovered['sent'] == 1
    stale_row.refresh_from_db()
    assert stale_row.status == EmailOutbox.Status.SENT


@pytest.mark.django_db
def test_admin_bookings_and_outbox_pagination_page_size_and_scope_isolation(
    roles_bundle, sample_event
):
    from apps.bookings.models import BookingMember
    from apps.notifications.services import enqueue_email

    other_ev = Event.objects.create(
        slug='unassigned-pagination-ev',
        official_name='UNASSIGNED EV',
        short_name='Unassigned',
        code='UA',
        category='Other',
        is_published=True,
        is_registration_open=True,
    )
    sample_event.assigned_coordinators.add(roles_bundle['coordinator'])

    # Create 210 bookings across two events (>200 legacy cap) to prove zero truncation
    leaders = User.objects.bulk_create([
        User(email=f'pg_leader_{i}@rec.edu', password='!', is_verified=True)
        for i in range(210)
    ])
    bookings = []
    for i in range(210):
        target_ev = sample_event if i < 205 else other_ev
        bookings.append(
            Booking(
                event=target_ev,
                leader=leaders[i],
                booking_ref=f'PG27-{i:04d}',
                team_name=f'Team {i}',
                amount_paise=20000,
                status=Booking.Status.CONFIRMED,
            )
        )
    created = Booking.objects.bulk_create(bookings)
    BookingMember.objects.bulk_create([
        BookingMember(
            booking=b,
            full_name=f'Member {idx}',
            email=f'pg{idx}@rec.edu',
            phone=f'98{idx:08d}',
            college='REC',
            year_of_study='II Year',
            is_leader=True,
        )
        for idx, b in enumerate(created)
    ])

    vol_cli = APIClient()
    vol_cli.force_authenticate(user=roles_bundle['volunteer'])
    assert vol_cli.get('/api/admin/bookings/').status_code == 403
    assert vol_cli.get('/api/admin/outbox/').status_code == 403

    fin_cli = APIClient()
    fin_cli.force_authenticate(user=roles_bundle['finance'])
    p1 = fin_cli.get('/api/admin/bookings/?page=1&page_size=25')
    assert p1.status_code == 200
    assert p1.json()['count'] == 210
    assert len(p1.json()['results']) == 25

    p9 = fin_cli.get('/api/admin/bookings/?page=9&page_size=25')
    assert p9.status_code == 200
    assert len(p9.json()['results']) == 10

    # max_page_size=200 enforced
    capped = fin_cli.get('/api/admin/bookings/?page=1&page_size=500')
    assert capped.status_code == 200
    assert len(capped.json()['results']) == 200

    # Coordinator sees only all 205 of their assigned event across pages, never other_ev
    coord_cli = APIClient()
    coord_cli.force_authenticate(user=roles_bundle['coordinator'])
    cp = coord_cli.get('/api/admin/bookings/?page=1&page_size=200')
    assert cp.status_code == 200
    assert cp.json()['count'] == 205
    cp2 = coord_cli.get('/api/admin/bookings/?page=2&page_size=200')
    assert cp2.status_code == 200
    assert len(cp2.json()['results']) == 5
    all_coord_slugs = {row['event']['slug'] for row in cp.json()['results'] + cp2.json()['results']}
    assert all_coord_slugs == {sample_event.slug}

    # Outbox pagination + status filter + counts
    for idx in range(55):
        enqueue_email(
            recipient_email=f'ob{idx}@rec.edu',
            subject=f'Subj {idx}',
            body_text='Body',
            template_key='GENERIC',
            dispatch_after_commit=False,
        )
    ob_res = fin_cli.get('/api/admin/outbox/?page=2&page_size=20&status=PENDING')
    assert ob_res.status_code == 200
    ob_json = ob_res.json()
    assert ob_json['count'] == 55
    assert len(ob_json['results']) == 20
    assert ob_json['counts']['pending'] == 55