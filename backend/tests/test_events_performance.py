from datetime import timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.bookings.models import Booking, BookingMember
from apps.bookings.services import annotate_event_occupancy
from apps.events.models import Event
from apps.payments.models import Payment


@pytest.fixture
def perf_events_bundle(db):
    now = timezone.now()
    u1 = User.objects.create_user(email='perf-u1@rec.edu', password='StrongPassword!27', is_verified=True)
    u2 = User.objects.create_user(email='perf-u2@rec.edu', password='StrongPassword!27', is_verified=True)
    u3 = User.objects.create_user(email='perf-u3@rec.edu', password='StrongPassword!27', is_verified=True)
    u4 = User.objects.create_user(email='perf-u4@rec.edu', password='StrongPassword!27', is_verified=True)
    admin = User.objects.create_user(
        email='perf-admin@rec.edu',
        password='StrongPassword!27',
        role=User.Role.SUPER_ADMIN,
        is_verified=True,
    )

    ev_bookings = Event.objects.create(
        slug='perf-bookings-ev',
        official_name='Perf Bookings Event',
        short_name='Perf B',
        description='Detailed brief that must only appear in detail endpoint.',
        eligibility='All college students.',
        rules=['Rule one', 'Rule two'],
        judging_criteria=[{'label': 'Story', 'weight': '50%'}],
        content_sections=[{'id': 's1', 'type': 'overview', 'heading': 'OVERVIEW', 'body': 'Long body text.' * 20}],
        pull_quotes=[{'text': 'Cinema lives.', 'author': 'REC'}],
        registration_mode=Event.RegistrationMode.TEAM,
        capacity=10,
        capacity_unit=Event.CapacityUnit.BOOKINGS,
        fee_paise=30000,
        is_published=True,
        is_registration_open=True,
        is_schedule_published=True,
        day=Event.FestivalDay.DAY_1,
    )
    ev_participants = Event.objects.create(
        slug='perf-participants-ev',
        official_name='Perf Participants Event',
        short_name='Perf P',
        description='Participants capacity event description.',
        registration_mode=Event.RegistrationMode.TEAM,
        capacity=20,
        capacity_unit=Event.CapacityUnit.PARTICIPANTS,
        fee_paise=20000,
        is_published=True,
        is_registration_open=True,
    )

    # Confirmed booking (2 members) on ev_bookings
    b1 = Booking.objects.create(
        event=ev_bookings,
        leader=u1,
        booking_type=Event.RegistrationMode.TEAM,
        status=Booking.Status.CONFIRMED,
        amount_paise=30000,
        currency='INR',
    )
    BookingMember.objects.create(booking=b1, full_name='A', email=u1.email, phone='9999999901', college='REC', is_leader=True)
    BookingMember.objects.create(booking=b1, full_name='B', email='b@rec.edu', phone='9999999902', college='REC')

    # Active PENDING_PAYMENT hold on ev_bookings
    Booking.objects.create(
        event=ev_bookings,
        leader=u2,
        booking_type=Event.RegistrationMode.TEAM,
        status=Booking.Status.PENDING_PAYMENT,
        amount_paise=30000,
        currency='INR',
        reservation_expires_at=now + timedelta(minutes=10),
    )

    # Expired PENDING_PAYMENT with NO unresolved payment (must NOT occupy capacity)
    Booking.objects.create(
        event=ev_bookings,
        leader=u3,
        booking_type=Event.RegistrationMode.TEAM,
        status=Booking.Status.PENDING_PAYMENT,
        amount_paise=30000,
        currency='INR',
        reservation_expires_at=now - timedelta(minutes=5),
    )

    # PAYMENT_FAILED WITH an unresolved CREATED payment (MUST occupy capacity)
    b4 = Booking.objects.create(
        event=ev_bookings,
        leader=u4,
        booking_type=Event.RegistrationMode.TEAM,
        status=Booking.Status.PAYMENT_FAILED,
        amount_paise=30000,
        currency='INR',
    )
    Payment.objects.create(
        booking=b4,
        razorpay_order_id='order_PERF_UNRES',
        amount_paise=30000,
        currency='INR',
        status=Payment.Status.CREATED,
    )

    # Participants-mode event: confirmed team of 3 + active pending team of 2 = 5 occupied / 15 left
    bp1 = Booking.objects.create(
        event=ev_participants,
        leader=u1,
        booking_type=Event.RegistrationMode.TEAM,
        status=Booking.Status.CONFIRMED,
        amount_paise=20000,
        currency='INR',
    )
    for i in range(3):
        BookingMember.objects.create(
            booking=bp1, full_name=f'P{i}', email=f'p{i}@rec.edu', phone=f'999999991{i}', college='REC', is_leader=(i == 0)
        )
    bp2 = Booking.objects.create(
        event=ev_participants,
        leader=u2,
        booking_type=Event.RegistrationMode.TEAM,
        status=Booking.Status.PAYMENT_UNCERTAIN,
        amount_paise=20000,
        currency='INR',
    )
    for i in range(2):
        BookingMember.objects.create(
            booking=bp2, full_name=f'Q{i}', email=f'q{i}@rec.edu', phone=f'999999992{i}', college='REC', is_leader=(i == 0)
        )

    return {'admin': admin, 'ev_bookings': ev_bookings, 'ev_participants': ev_participants, 'now': now}


@pytest.mark.django_db
def test_include_pending_false_matches_true_for_capacity_and_reduces_sql_subqueries(perf_events_bundle):
    now = perf_events_bundle['now']
    with CaptureQueriesContext(connection) as ctx_full:
        full_events = {
            e.slug: e
            for e in annotate_event_occupancy(Event.objects.filter(is_published=True), now=now, include_pending=True)
        }
    with CaptureQueriesContext(connection) as ctx_pub:
        pub_events = {
            e.slug: e
            for e in annotate_event_occupancy(Event.objects.filter(is_published=True), now=now, include_pending=False)
        }

    # Exact occupancy match across BOOKINGS and PARTICIPANTS modes
    for slug in ('perf-bookings-ev', 'perf-participants-ev'):
        assert pub_events[slug].annotated_occupied_bookings == full_events[slug].annotated_occupied_bookings
        assert pub_events[slug].annotated_occupied_participants == full_events[slug].annotated_occupied_participants

    # Pending counts preserved for include_pending=True (admin default)
    assert full_events['perf-bookings-ev'].annotated_pending_bookings == 2  # active hold + failed-with-unresolved
    assert full_events['perf-participants-ev'].annotated_pending_participants == 2

    # SQL omits pending subqueries when include_pending=False
    full_sql = ctx_full.captured_queries[0]['sql']
    pub_sql = ctx_pub.captured_queries[0]['sql']
    assert 'annotated_pending_bookings' in full_sql
    assert 'annotated_pending_participants' in full_sql
    assert 'annotated_pending_bookings' not in pub_sql
    assert 'annotated_pending_participants' not in pub_sql
    assert len(pub_sql) < len(full_sql)


@pytest.mark.django_db
def test_public_list_serializer_is_lightweight_while_detail_and_admin_remain_complete(perf_events_bundle):
    cli = APIClient()
    with CaptureQueriesContext(connection) as ctx:
        list_res = cli.get('/api/events/')
    assert list_res.status_code == 200
    assert len(ctx.captured_queries) == 2

    items = {item['slug']: item for item in list_res.json()}
    ev_b = items['perf-bookings-ev']
    ev_p = items['perf-participants-ev']

    # Heavy dossier fields omitted from lightweight list endpoint
    for field in ('description', 'content_sections', 'eligibility', 'rules', 'judging_criteria', 'pull_quotes'):
        assert field not in ev_b

    # Carousel / booking / capacity fields preserved accurately
    assert ev_b['remaining_capacity'] == 7  # 10 - (confirmed + active hold + failed-with-unresolved)
    assert ev_p['remaining_capacity'] == 15  # 20 - (3 confirmed + 2 uncertain)

    # Full detail endpoint preserves complete dossier content
    detail_res = cli.get('/api/events/perf-bookings-ev/')
    assert detail_res.status_code == 200
    detail = detail_res.json()
    assert detail['description'] == 'Detailed brief that must only appear in detail endpoint.'
    assert detail['eligibility'] == 'All college students.'
    assert detail['rules'] == ['Rule one', 'Rule two']
    assert detail['judging_criteria'] == [{'label': 'Story', 'weight': '50%'}]
    assert len(detail['content_sections']) == 1
    assert detail['remaining_capacity'] == 7

    # List payload is strictly smaller than detail-inclusive schedule? Compare schedule also uses lightweight serializer
    sched_res = cli.get('/api/schedule/')
    assert sched_res.status_code == 200
    assert 'content_sections' not in sched_res.json()['scheduled'][0]

    # Admin endpoint keeps exact pending counts for organizers
    admin_cli = APIClient()
    admin_cli.force_authenticate(user=perf_events_bundle['admin'])
    admin_res = admin_cli.get('/api/admin/events/')
    assert admin_res.status_code == 200
    admin_items = {item['slug']: item for item in admin_res.json()}
    assert admin_items['perf-bookings-ev']['pending_bookings_count'] == 2
    assert admin_items['perf-participants-ev']['pending_participants_count'] == 2
