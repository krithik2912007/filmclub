from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.bookings.models import Booking, BookingMember
from apps.events.models import Event
from apps.notifications.models import EmailOutbox
from apps.payments.models import (
    FinancialEvent,
    OpsAlertState,
    Payment,
    PaymentOrderAttempt,
    ReconciliationRun,
    WebhookEvent,
)


@pytest.fixture
def ops_wiring_data(db):
    finance_admin = User.objects.create_user(
        email='finance-ops@rec.edu',
        password='StrongPassword2027!',
        full_name='Finance Lead',
        role=User.Role.FINANCE_ADMIN,
        is_verified=True,
        is_staff=True,
    )
    super_admin = User.objects.create_user(
        email='super-ops@rec.edu',
        password='StrongPassword2027!',
        full_name='Super Lead',
        role=User.Role.SUPER_ADMIN,
        is_verified=True,
        is_staff=True,
        is_superuser=True,
    )
    assigned_coord = User.objects.create_user(
        email='coord-assigned@rec.edu',
        password='StrongPassword2027!',
        full_name='Assigned Coordinator',
        role=User.Role.EVENT_COORDINATOR,
        is_verified=True,
    )
    unassigned_coord = User.objects.create_user(
        email='coord-unassigned@rec.edu',
        password='StrongPassword2027!',
        full_name='Unassigned Coordinator',
        role=User.Role.EVENT_COORDINATOR,
        is_verified=False,
    )
    participant = User.objects.create_user(
        email='participant-ops@rec.edu',
        password='StrongPassword2027!',
        full_name='Participant Ops',
        role=User.Role.PARTICIPANT,
        is_verified=True,
    )
    volunteer = User.objects.create_user(
        email='volunteer-ops@rec.edu',
        password='StrongPassword2027!',
        full_name='Volunteer Ops',
        role=User.Role.VOLUNTEER,
        is_verified=True,
    )

    event_a = Event.objects.create(
        slug='assigned-screening',
        official_name='ASSIGNED SCREENING',
        short_name='Assigned',
        category='Screening',
        registration_mode=Event.RegistrationMode.TEAM,
        fee_paise=50000,
        capacity=1,
        is_published=True,
        is_registration_open=True,
        is_schedule_published=False,
    )
    event_a.assigned_coordinators.add(assigned_coord)

    event_b = Event.objects.create(
        slug='other-workshop',
        official_name='OTHER WORKSHOP',
        short_name='Other',
        category='Workshop',
        registration_mode=Event.RegistrationMode.INDIVIDUAL,
        fee_paise=20000,
        capacity=10,
        is_published=True,
        is_registration_open=True,
        is_schedule_published=True,
    )

    booking_manual = Booking.objects.create(
        event=event_a,
        leader=participant,
        team_name='Frame Runners',
        booking_type=Event.RegistrationMode.TEAM,
        status=Booking.Status.MANUAL_REVIEW_REQUIRED,
        amount_paise=50000,
        reservation_generation=2,
    )
    BookingMember.objects.create(
        booking=booking_manual,
        full_name='Participant Ops',
        email=participant.email,
        phone='9876543210',
        college='REC',
        year_of_study='III Year',
        is_leader=True,
    )

    payment = Payment.objects.create(
        booking=booking_manual,
        razorpay_order_id='order_wiring_001',
        razorpay_payment_id='pay_wiring_001',
        amount_paise=50000,
        status=Payment.Status.FAILED,
        reservation_generation=1,
        failure_reason='Late capture on superseded hold generation #1.',
    )
    PaymentOrderAttempt.objects.create(
        booking=booking_manual,
        reservation_generation=2,
        idempotency_key='rcpt-wiring-001',
        status=PaymentOrderAttempt.Status.AMBIGUOUS,
        razorpay_order_id='',
        amount_paise=50000,
        recovery_attempts=1,
        last_error_classification='AMBIGUOUS_TIMEOUT',
        expires_at=timezone.now() + timedelta(minutes=5),
    )
    wh_event = WebhookEvent.objects.create(
        event_id='evt_wh_wiring_err',
        event_type='payment.captured',
        payload={'payload': {'payment': {'entity': {'id': 'pay_wiring_001', 'order_id': 'order_wiring_001'}}}},
        processed=False,
        processing_error='Simulated webhook error for investigation.',
    )
    fin_event = FinancialEvent.objects.create(
        external_event_id='wh_fin_wiring_001',
        event_type='payment.dispute.created',
        resolution_status=FinancialEvent.ResolutionStatus.UNRESOLVED,
        gateway_entity_id='disp_wiring_001',
        razorpay_order_id='order_wiring_001',
        razorpay_payment_id='pay_wiring_001',
        amount_paise=50000,
        booking=booking_manual,
        payment=payment,
        webhook_event=wh_event,
        summary='Gateway dispute opened for late capture payment.',
    )
    EmailOutbox.objects.create(
        recipient_email=participant.email,
        subject='Action Required',
        body_text='Pending email.',
        template_key='booking_manual_review',
        dedupe_key=f'wiring-outbox-{booking_manual.id}',
        booking=booking_manual,
        status=EmailOutbox.Status.FAILED,
        attempts=5,
        max_attempts=5,
        last_error='SMTP timeout',
    )
    ReconciliationRun.objects.create(
        trigger=ReconciliationRun.Trigger.ADMIN,
        status=ReconciliationRun.Status.SUCCEEDED,
        worker_id='test-worker',
        started_at=booking_manual.created_at + timedelta(seconds=5),
        completed_at=booking_manual.created_at + timedelta(seconds=6),
        checked_count=1,
        manual_review_count=1,
    )
    AuditLog.objects.create(
        actor=finance_admin,
        action='PAYMENT_STALE_GENERATION_MANUAL_REVIEW',
        target_type='Booking',
        target_id=str(booking_manual.id),
        reason='Late capture detected on stale hold #1 after seat exhaustion.',
        metadata={'booking_ref': booking_manual.booking_ref},
    )
    OpsAlertState.objects.create(
        alert_code='MANUAL_REVIEW_REQUIRED',
        is_active=True,
        last_severity='CRITICAL',
        last_count=1,
        first_detected_at=booking_manual.created_at,
        last_notified_at=timezone.now(),
        last_delivery_status=OpsAlertState.DeliveryStatus.SENT,
    )

    other_booking = Booking.objects.create(
        event=event_b,
        leader=participant,
        booking_type=Event.RegistrationMode.INDIVIDUAL,
        status=Booking.Status.PENDING_PAYMENT,
        amount_paise=20000,
    )
    Booking.objects.create(
        event=event_a,
        leader=participant,
        team_name='Confirmed Crew',
        booking_type=Event.RegistrationMode.TEAM,
        status=Booking.Status.CONFIRMED,
        amount_paise=50000,
    )

    return {
        'finance_admin': finance_admin,
        'super_admin': super_admin,
        'assigned_coord': assigned_coord,
        'unassigned_coord': unassigned_coord,
        'participant': participant,
        'volunteer': volunteer,
        'event_a': event_a,
        'event_b': event_b,
        'booking_manual': booking_manual,
        'other_booking': other_booking,
        'fin_event': fin_event,
    }


@pytest.mark.django_db
def test_booking_investigation_endpoint_returns_chronological_evidence_and_enforces_rbac(ops_wiring_data):
    booking = ops_wiring_data['booking_manual']
    other_booking = ops_wiring_data['other_booking']

    anon_client = APIClient()
    assert anon_client.get(f'/api/admin/bookings/{booking.id}/investigation/').status_code in {401, 403}

    part_client = APIClient()
    part_client.force_authenticate(user=ops_wiring_data['participant'])
    assert part_client.get(f'/api/admin/bookings/{booking.id}/investigation/').status_code == 403

    vol_client = APIClient()
    vol_client.force_authenticate(user=ops_wiring_data['volunteer'])
    assert vol_client.get(f'/api/admin/bookings/{booking.id}/investigation/').status_code == 403

    # Coordinator can inspect assigned event booking with strict financial/email telemetry redaction,
    # and receives 403 on unassigned event bookings.
    coord_client = APIClient()
    coord_client.force_authenticate(user=ops_wiring_data['assigned_coord'])
    assert coord_client.get(f'/api/admin/bookings/{other_booking.id}/investigation/').status_code == 403

    # Record a finance-only investigation note first so we verify coordinators do not receive it
    fin_client = APIClient()
    fin_client.force_authenticate(user=ops_wiring_data['finance_admin'])
    note_res = fin_client.post(
        f'/api/admin/bookings/{booking.id}/investigation-note/',
        {'note': 'CONFIDENTIAL_FINANCE_NOTE order_wiring_001 pay_wiring_001'},
        format='json',
    )
    assert note_res.status_code == 201

    coord_res = coord_client.get(f'/api/admin/bookings/{booking.id}/investigation/')
    assert coord_res.status_code == 200
    coord_data = coord_res.json()
    coord_raw_json = str(coord_data)

    assert coord_data['gateway_telemetry_restricted'] is True
    assert coord_data['statuses'] == {
        'gateway_status': 'RESTRICTED',
        'application_payment_status': 'RESTRICTED',
        'booking_status': 'MANUAL_REVIEW_REQUIRED',
        'ticket_status': 'NOT_ISSUED',
    }
    assert coord_data['payments'] == []
    assert coord_data['email_outbox'] == []
    assert coord_data['order_attempts'] == []
    assert coord_data['financial_events'] == []
    assert coord_data['webhook_events'] == []
    assert coord_data['reconciliation_runs'] == []

    coord_categories = {item['category'] for item in coord_data['timeline']}
    assert 'PAYMENT' not in coord_categories
    assert 'EMAIL' not in coord_categories
    assert 'BOOKING_INVESTIGATION_NOTE' not in coord_raw_json
    assert 'FINANCIAL_EVENT_ACKNOWLEDGED' not in coord_raw_json
    assert 'CONFIDENTIAL_FINANCE_NOTE' not in coord_raw_json
    assert 'order_wiring_001' not in coord_raw_json
    assert 'pay_wiring_001' not in coord_raw_json
    assert 'SMTP timeout' not in coord_raw_json
    assert 'Superseded' not in coord_data['manual_review_reason']
    assert 'superseded' not in coord_data['manual_review_reason'].lower()
    assert 'restricted' in coord_data['manual_review_reason'].lower()

    # Also verify a legacy BOOKING_CONFIRMED AuditLog with sensitive top-level & nested payment metadata
    # stays visible to EVENT_COORDINATOR for safe booking info while redacting all payment identifiers
    # without modifying the stored AuditLog database row.
    confirmed_leader = User.objects.create_user(
        email='confirmed-leader-ops@rec.edu',
        password='StrongPassword2027!',
        full_name='Confirmed Leader',
        role=User.Role.PARTICIPANT,
        is_verified=True,
    )
    confirmed_booking = Booking.objects.create(
        event=ops_wiring_data['event_a'],
        leader=confirmed_leader,
        team_name='Confirmed Redaction Crew',
        booking_type=Event.RegistrationMode.TEAM,
        status=Booking.Status.CONFIRMED,
        amount_paise=50000,
    )
    confirmed_audit = AuditLog.objects.create(
        actor=ops_wiring_data['participant'],
        action='BOOKING_CONFIRMED',
        target_type='Booking',
        target_id=str(confirmed_booking.id),
        reason=f'Booking confirmed for {confirmed_booking.booking_ref} via order_legacy_999',
        metadata={
            'booking_ref': confirmed_booking.booking_ref,
            'ticket_code': 'FF27-TKT-LEGACY',
            'source': 'razorpay_verify',
            'razorpay_order_id': 'order_legacy_999',
            'razorpay_payment_id': 'pay_legacy_888',
            'payment_id': 'pay_alias_777',
            'order_id': 'order_alias_666',
            'nested_context': {
                'stage': 'verified',
                'razorpay_order_id': 'order_nested_555',
                'razorpay_payment_id': 'pay_nested_444',
                'gateway_payload': {'id': 'pay_nested_444'},
                'gateway_ref': 'gw_secret_333',
            },
            'items': [{'label': 'slot', 'payment_id': 'pay_list_222'}],
        },
    )

    coord_conf_res = coord_client.get(f'/api/admin/bookings/{confirmed_booking.id}/investigation/')
    assert coord_conf_res.status_code == 200
    coord_conf_data = coord_conf_res.json()
    coord_conf_str = str(coord_conf_data)

    for leaked in (
        'order_legacy_999',
        'pay_legacy_888',
        'pay_alias_777',
        'order_alias_666',
        'order_nested_555',
        'pay_nested_444',
        'gw_secret_333',
        'pay_list_222',
    ):
        assert leaked not in coord_conf_str

    confirmed_logs = [l for l in coord_conf_data['audit_logs'] if l['action'] == 'BOOKING_CONFIRMED']
    assert len(confirmed_logs) == 1
    c_meta = confirmed_logs[0]['metadata']
    assert c_meta['booking_ref'] == confirmed_booking.booking_ref
    assert c_meta['ticket_code'] == 'FF27-TKT-LEGACY'
    assert c_meta['source'] == 'razorpay_verify'
    assert 'razorpay_order_id' not in c_meta
    assert 'razorpay_payment_id' not in c_meta
    assert 'payment_id' not in c_meta
    assert 'order_id' not in c_meta
    assert c_meta['nested_context'] == {'stage': 'verified'}
    assert c_meta['items'] == [{'label': 'slot'}]

    # DB row must remain unmodified
    confirmed_audit.refresh_from_db()
    assert confirmed_audit.metadata['razorpay_order_id'] == 'order_legacy_999'
    assert confirmed_audit.metadata['razorpay_payment_id'] == 'pay_legacy_888'

    # Finance Admin retains full authorized metadata on BOOKING_CONFIRMED
    fin_conf_res = fin_client.get(f'/api/admin/bookings/{confirmed_booking.id}/investigation/')
    assert fin_conf_res.status_code == 200
    fin_confirmed_logs = [l for l in fin_conf_res.json()['audit_logs'] if l['action'] == 'BOOKING_CONFIRMED']
    assert len(fin_confirmed_logs) == 1
    assert fin_confirmed_logs[0]['metadata']['razorpay_order_id'] == 'order_legacy_999'
    assert fin_confirmed_logs[0]['metadata']['razorpay_payment_id'] == 'pay_legacy_888'

    # Finance admin receives complete evidence dossier, separated 4 statuses, and sorted timeline
    res = fin_client.get(f'/api/admin/bookings/{booking.id}/investigation/')
    assert res.status_code == 200
    data = res.json()

    assert data['gateway_telemetry_restricted'] is False
    assert data['booking']['booking_ref'] == booking.booking_ref
    assert data['statuses'] == {
        'gateway_status': 'CAPTURED_AT_GATEWAY (webhook observed)',
        'application_payment_status': 'FAILED',
        'booking_status': 'MANUAL_REVIEW_REQUIRED',
        'ticket_status': 'NOT_ISSUED',
    }
    assert 'Late capture detected on stale hold #1' in data['manual_review_reason']
    assert len(data['payments']) == 1
    assert len(data['order_attempts']) == 1
    assert len(data['financial_events']) == 1
    assert len(data['webhook_events']) == 1
    assert len(data['email_outbox']) == 1
    assert len(data['audit_logs']) >= 1
    assert data['resolution_support']['in_app_resolution_supported'] is False

    timestamps = [item['timestamp'] for item in data['timeline']]
    assert timestamps == sorted(timestamps)


@pytest.mark.django_db
def test_investigation_note_endpoint_audits_without_mutating_manual_review_status(ops_wiring_data):
    booking = ops_wiring_data['booking_manual']

    coord_client = APIClient()
    coord_client.force_authenticate(user=ops_wiring_data['assigned_coord'])
    assert (
        coord_client.post(
            f'/api/admin/bookings/{booking.id}/investigation-note/',
            {'note': 'Coordinator should not post finance ops notes.'},
            format='json',
        ).status_code
        == 403
    )

    fin_client = APIClient()
    fin_client.force_authenticate(user=ops_wiring_data['finance_admin'])
    empty_res = fin_client.post(
        f'/api/admin/bookings/{booking.id}/investigation-note/',
        {'note': '   '},
        format='json',
    )
    assert empty_res.status_code == 400

    ok_res = fin_client.post(
        f'/api/admin/bookings/{booking.id}/investigation-note/',
        {'note': 'Verified with Razorpay dispute case #4412; awaiting committee sign-off.'},
        format='json',
    )
    assert ok_res.status_code == 201
    assert ok_res.json()['action'] == 'BOOKING_INVESTIGATION_NOTE'

    booking.refresh_from_db()
    assert booking.status == Booking.Status.MANUAL_REVIEW_REQUIRED
    assert getattr(booking, 'ticket', None) is None
    assert AuditLog.objects.filter(
        action='BOOKING_INVESTIGATION_NOTE',
        target_type='Booking',
        target_id=str(booking.id),
    ).exists()


@pytest.mark.django_db
def test_financial_event_acknowledge_endpoint_and_enriched_health_alerts(ops_wiring_data):
    fin_event = ops_wiring_data['fin_event']
    booking = ops_wiring_data['booking_manual']
    fin_client = APIClient()
    fin_client.force_authenticate(user=ops_wiring_data['finance_admin'])

    # Missing reason -> 400
    assert (
        fin_client.post(
            f'/api/admin/payments/financial-events/{fin_event.id}/acknowledge/',
            {'reason': ''},
            format='json',
        ).status_code
        == 400
    )

    # Health check returns enriched alert refs + timestamps + notification state before ack
    health_before = fin_client.get('/api/admin/payments/health/')
    assert health_before.status_code == 200
    hb_data = health_before.json()
    manual_alert = next(a for a in hb_data['alerts'] if a['code'] == 'MANUAL_REVIEW_REQUIRED')
    assert booking.booking_ref in manual_alert['affected_refs']
    assert manual_alert['first_detected_at'] is not None
    assert manual_alert['latest_occurrence_at'] is not None
    assert manual_alert['last_delivery_status'] == 'SENT'

    advisory_codes = {w['code'] for w in hb_data['advisory_warnings']}
    assert 'EVENT_CAPACITY_REACHED' in advisory_codes
    assert 'EVENT_NO_COORDINATOR_ASSIGNED' in advisory_codes
    assert 'EVENT_SCHEDULE_UNPUBLISHED' in advisory_codes
    # Finance admin should NOT receive user management warnings
    assert 'COORDINATOR_UNASSIGNED_USER' not in advisory_codes

    # Super admin DOES receive user management warnings
    super_client = APIClient()
    super_client.force_authenticate(user=ops_wiring_data['super_admin'])
    super_health = super_client.get('/api/admin/payments/health/').json()
    super_advisory = {w['code'] for w in super_health['advisory_warnings']}
    assert 'COORDINATOR_UNASSIGNED_USER' in super_advisory

    # Filter Financial Events by LINKED vs UNRESOLVED vs ACKNOWLEDGED
    linked_event = FinancialEvent.objects.create(
        external_event_id='wh_fin_wiring_linked',
        event_type='payment.captured',
        resolution_status=FinancialEvent.ResolutionStatus.LINKED,
        gateway_entity_id='pay_linked_001',
        razorpay_order_id='order_linked_001',
        razorpay_payment_id='pay_linked_001',
        amount_paise=50000,
        booking=booking,
        summary='Linked payment event.',
    )

    # Acknowledge financial event
    ack_res = fin_client.post(
        f'/api/admin/payments/financial-events/{fin_event.id}/acknowledge/',
        {'reason': 'Reviewed in Razorpay dashboard and documented.'},
        format='json',
    )
    assert ack_res.status_code == 200
    assert ack_res.json()['resolution_status'] == 'ACKNOWLEDGED'

    # Re-acknowledging returns 409
    assert (
        fin_client.post(
            f'/api/admin/payments/financial-events/{fin_event.id}/acknowledge/',
            {'reason': 'Duplicate ack'},
            format='json',
        ).status_code
        == 409
    )

    # Verify each supported ResolutionStatus filter returns only matching records
    linked_res = fin_client.get('/api/admin/payments/financial-events/?resolution_status=LINKED')
    assert linked_res.status_code == 200
    assert {r['id'] for r in linked_res.json()['results']} == {str(linked_event.id)}

    ack_list_res = fin_client.get('/api/admin/payments/financial-events/?resolution_status=ACKNOWLEDGED')
    assert ack_list_res.status_code == 200
    assert {r['id'] for r in ack_list_res.json()['results']} == {str(fin_event.id)}

    unresolved_res = fin_client.get('/api/admin/payments/financial-events/?resolution_status=UNRESOLVED')
    assert unresolved_res.status_code == 200
    assert unresolved_res.json()['results'] == []

    booking.refresh_from_db()
    assert booking.status == Booking.Status.MANUAL_REVIEW_REQUIRED
    assert AuditLog.objects.filter(
        action='FINANCIAL_EVENT_ACKNOWLEDGED',
        target_id=str(fin_event.id),
    ).exists()


@pytest.mark.django_db
def test_admin_users_coordinated_events_and_audit_log_filtering(ops_wiring_data):
    super_client = APIClient()
    super_client.force_authenticate(user=ops_wiring_data['super_admin'])

    users_res = super_client.get('/api/admin/users/?q=coord-assigned')
    assert users_res.status_code == 200
    rows = users_res.json()
    assert len(rows) == 1
    assert rows[0]['coordinated_events'] == [
        {
            'id': ops_wiring_data['event_a'].id,
            'slug': 'assigned-screening',
            'official_name': 'ASSIGNED SCREENING',
        }
    ]

    # Audit log search filter by booking_ref/target_id/action
    booking = ops_wiring_data['booking_manual']
    audit_res = super_client.get(f'/api/admin/audit-logs/?q={booking.id}')
    assert audit_res.status_code == 200
    audit_ids = {item['target_id'] for item in audit_res.json()}
    assert str(booking.id) in audit_ids

    filtered_empty = super_client.get('/api/admin/audit-logs/?q=DOES_NOT_EXIST_TOKEN_999')
    assert filtered_empty.status_code == 200
    assert filtered_empty.json() == []
