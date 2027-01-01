import re
from datetime import timedelta
from functools import reduce
import operator
from urllib.parse import urlparse
from django.db import transaction
from django.db.models import Case, Count, Exists, IntegerField, OuterRef, Q, Subquery, Sum, Value, When
from django.db.models.functions import Coalesce, Greatest
from django.http import Http404
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.events.models import Event
from .models import Booking, BookingMember

RESERVATION_HOLD_SECONDS = 450  # 7 minutes 30 seconds


class BookingConflictError(Exception):
    """Raised when capacity is full, booking cannot be modified, or duplicate active booking exists."""


def count_booking_capacity_units(*, booking_type: str, member_count: int, unit: str) -> int:
    """
    Unified capacity/attendance unit calculator used across booking, payment, and check-in stats.
    - BOOKINGS: 1 unit per booking
    - PARTICIPANTS: 1 for INDIVIDUAL, GREATEST(1, member_count) for TEAM (legacy 0-member fallback = 1)
    """
    if unit == Event.CapacityUnit.BOOKINGS:
        return 1
    if booking_type == Event.RegistrationMode.INDIVIDUAL:
        return 1
    return max(1, int(member_count or 0))


def _unresolved_payment_exists_subquery(booking_outer_ref: str = 'pk'):
    """
    True whenever a booking has any created/authorized/failed Razorpay order (since Razorpay
    orders remain payable upstream without a gateway cancel API) or an unresolved order attempt.
    """
    from apps.payments.models import Payment, PaymentOrderAttempt

    has_order = Exists(
        Payment.objects.filter(
            booking_id=OuterRef(booking_outer_ref),
            status__in=[
                Payment.Status.CREATED,
                Payment.Status.AUTHORIZED,
                Payment.Status.FAILED,
            ],
        )
    )
    has_attempt = Exists(
        PaymentOrderAttempt.objects.filter(
            booking_id=OuterRef(booking_outer_ref),
            status__in=[
                PaymentOrderAttempt.Status.IN_PROGRESS,
                PaymentOrderAttempt.Status.AMBIGUOUS,
            ],
        )
    )
    return has_order | has_attempt


def get_active_bookings_queryset(event: Event, now, *, exclude_booking_id=None):
    """
    Return all bookings currently occupying event capacity:
    - CONFIRMED
    - PAYMENT_UNCERTAIN (payment still processing / uncertain / payable order exists past deadline)
    - Active PENDING_PAYMENT (reservation_expires_at > now)
    - Past-deadline PENDING_PAYMENT or PAYMENT_FAILED that still has a Razorpay order or
      unresolved PaymentOrderAttempt (never release capacity while an old order can still be paid).
    """
    unresolved = _unresolved_payment_exists_subquery('pk')
    qs = Booking.objects.filter(event=event).filter(
        Q(status__in=[Booking.Status.CONFIRMED, Booking.Status.PAYMENT_UNCERTAIN])
        | Q(status=Booking.Status.PENDING_PAYMENT, reservation_expires_at__gt=now)
        | (Q(status__in=[Booking.Status.PENDING_PAYMENT, Booking.Status.PAYMENT_FAILED]) & unresolved)
    )
    if exclude_booking_id is not None:
        qs = qs.exclude(pk=exclude_booking_id)
    return qs


def _member_count_subquery():
    return Coalesce(
        Subquery(
            BookingMember.objects.filter(booking_id=OuterRef('pk'))
            .values('booking_id')
            .annotate(cnt=Count('id'))
            .values('cnt')[:1],
            output_field=IntegerField(),
        ),
        Value(0),
        output_field=IntegerField(),
    )


def count_occupied_capacity_units(
    event: Event,
    now,
    *,
    exclude_booking_id=None,
    unit_override: str | None = None,
) -> int:
    """Count occupied capacity units (BOOKINGS or PARTICIPANTS) using one SQL query under Event lock."""
    active = get_active_bookings_queryset(event, now, exclude_booking_id=exclude_booking_id)
    unit = unit_override or event.capacity_unit
    if unit == Event.CapacityUnit.BOOKINGS:
        return active.count()

    row = active.annotate(
        participant_units=Case(
            When(booking_type=Event.RegistrationMode.INDIVIDUAL, then=Value(1)),
            default=Greatest(Value(1), _member_count_subquery()),
            output_field=IntegerField(),
        )
    ).aggregate(total=Coalesce(Sum('participant_units'), Value(0)))
    return int(row['total'] or 0)


def get_event_occupancy_snapshot(event: Event, now=None) -> dict[str, int | None]:
    """Single-query occupancy & remaining capacity breakdown for public/admin serializers."""
    ref_now = now or timezone.now()
    active = get_active_bookings_queryset(event, ref_now)
    agg = active.annotate(
        participant_units=Case(
            When(booking_type=Event.RegistrationMode.INDIVIDUAL, then=Value(1)),
            default=Greatest(Value(1), _member_count_subquery()),
            output_field=IntegerField(),
        )
    ).aggregate(
        occupied_bookings=Count('id'),
        occupied_participants=Coalesce(Sum('participant_units'), Value(0)),
        pending_bookings_count=Count(
            'id',
            filter=Q(status__in=[Booking.Status.PENDING_PAYMENT, Booking.Status.PAYMENT_UNCERTAIN]),
        ),
        pending_participants_count=Coalesce(
            Sum(
                'participant_units',
                filter=Q(status__in=[Booking.Status.PENDING_PAYMENT, Booking.Status.PAYMENT_UNCERTAIN]),
            ),
            Value(0),
        ),
    )
    occupied_bookings = int(agg['occupied_bookings'] or 0)
    occupied_participants = int(agg['occupied_participants'] or 0)
    occupied_for_unit = (
        occupied_participants
        if event.capacity_unit == Event.CapacityUnit.PARTICIPANTS
        else occupied_bookings
    )
    remaining_capacity = (
        max(0, event.capacity - occupied_for_unit)
        if event.capacity is not None
        else None
    )
    return {
        'occupied_bookings': occupied_bookings,
        'occupied_participants': occupied_participants,
        'pending_bookings_count': int(agg['pending_bookings_count'] or 0),
        'pending_participants_count': int(agg['pending_participants_count'] or 0),
        'remaining_capacity': remaining_capacity,
    }


def annotate_event_occupancy(queryset, now=None, *, include_pending: bool = True):
    """Annotate Event queryset with active bookings/participants counts without N+1 queries."""
    ref_now = now or timezone.now()
    unresolved_exists = _unresolved_payment_exists_subquery('pk')
    active_filter = (
        Q(status__in=[Booking.Status.CONFIRMED, Booking.Status.PAYMENT_UNCERTAIN])
        | Q(status=Booking.Status.PENDING_PAYMENT, reservation_expires_at__gt=ref_now)
        | (Q(status__in=[Booking.Status.PENDING_PAYMENT, Booking.Status.PAYMENT_FAILED]) & unresolved_exists)
    )

    booking_cnt_sq = (
        Booking.objects.filter(event_id=OuterRef('pk'))
        .filter(active_filter)
        .values('event_id')
        .annotate(c=Count('id'))
        .values('c')[:1]
    )

    per_booking_units = (
        Booking.objects.filter(event_id=OuterRef('pk'))
        .filter(active_filter)
        .annotate(
            p_units=Case(
                When(booking_type=Event.RegistrationMode.INDIVIDUAL, then=Value(1)),
                default=Greatest(Value(1), _member_count_subquery()),
                output_field=IntegerField(),
            )
        )
        .values('event_id')
        .annotate(total_p=Sum('p_units'))
        .values('total_p')[:1]
    )

    annotations = {
        'annotated_occupied_bookings': Coalesce(Subquery(booking_cnt_sq, output_field=IntegerField()), Value(0)),
        'annotated_occupied_participants': Coalesce(Subquery(per_booking_units, output_field=IntegerField()), Value(0)),
    }

    if include_pending:
        pending_filter = (
            Q(status=Booking.Status.PAYMENT_UNCERTAIN)
            | Q(status=Booking.Status.PENDING_PAYMENT, reservation_expires_at__gt=ref_now)
            | (Q(status__in=[Booking.Status.PENDING_PAYMENT, Booking.Status.PAYMENT_FAILED]) & unresolved_exists)
        )
        pending_booking_cnt_sq = (
            Booking.objects.filter(event_id=OuterRef('pk'))
            .filter(pending_filter)
            .values('event_id')
            .annotate(c=Count('id'))
            .values('c')[:1]
        )
        per_booking_pending_units = (
            Booking.objects.filter(event_id=OuterRef('pk'))
            .filter(pending_filter)
            .annotate(
                p_units=Case(
                    When(booking_type=Event.RegistrationMode.INDIVIDUAL, then=Value(1)),
                    default=Greatest(Value(1), _member_count_subquery()),
                    output_field=IntegerField(),
                )
            )
            .values('event_id')
            .annotate(total_p=Sum('p_units'))
            .values('total_p')[:1]
        )
        annotations['annotated_pending_bookings'] = Coalesce(
            Subquery(pending_booking_cnt_sq, output_field=IntegerField()), Value(0)
        )
        annotations['annotated_pending_participants'] = Coalesce(
            Subquery(per_booking_pending_units, output_field=IntegerField()), Value(0)
        )

    return queryset.annotate(**annotations)


def normalize_phone(raw: str) -> str:
    digits = re.sub(r'\D', '', raw or '')
    if len(digits) > 10 and digits.startswith('91'):
        return digits[-10:]
    return digits


def assert_event_open_for_new_reservation(event: Event, now) -> None:
    if not event.is_published:
        raise ValidationError({'event_slug': 'Event not found or not published.'})
    if not event.is_registration_open:
        raise ValidationError({'event_slug': 'Registrations are currently closed for this event.'})
    if event.registration_opens_at and now < event.registration_opens_at:
        raise ValidationError({'event_slug': 'Registrations have not opened yet.'})
    if event.registration_closes_at and now > event.registration_closes_at:
        raise ValidationError({'event_slug': 'Registrations for this event have closed.'})


def expire_conclusively_unpaid_holds_for_event(event: Event, now) -> int:
    """
    Transition ONLY stale PENDING_PAYMENT bookings with zero Razorpay orders and zero
    unresolved PaymentOrderAttempt rows to EXPIRED. Any booking with an issued Razorpay order
    or unresolved attempt retains capacity until gateway-resolved.
    Must be called under Event.objects.select_for_update().
    """
    from apps.payments.models import Payment, PaymentOrderAttempt

    any_order = Exists(
        Payment.objects.filter(
            booking_id=OuterRef('pk'),
            status__in=[
                Payment.Status.CREATED,
                Payment.Status.AUTHORIZED,
                Payment.Status.CAPTURED,
                Payment.Status.FAILED,
            ],
        )
    )
    unresolved_attempt = Exists(
        PaymentOrderAttempt.objects.filter(
            booking_id=OuterRef('pk'),
            status__in=[PaymentOrderAttempt.Status.IN_PROGRESS, PaymentOrderAttempt.Status.AMBIGUOUS],
        )
    )
    return (
        Booking.objects.filter(
            event=event,
            status=Booking.Status.PENDING_PAYMENT,
            reservation_expires_at__lte=now,
        )
        .exclude(any_order | unresolved_attempt)
        .update(status=Booking.Status.EXPIRED, updated_at=now)
    )


def _validate_and_normalize_roster(
    *,
    event: Event,
    now,
    team_name: str,
    submission_link: str,
    members_data: list[dict],
    exclude_booking_id=None,
) -> list[dict]:
    """
    Validate submission URL, team bounds, member fields, cross-college policy,
    and per-event participant email uniqueness under Event.objects.select_for_update().
    """
    if event.requires_submission_link:
        cleaned_link = (submission_link or '').strip()
        if not cleaned_link:
            raise ValidationError(
                {'submission_link': 'A valid unlisted YouTube or Google Drive link is required.'}
            )
        parsed = urlparse(cleaned_link)
        host = (parsed.netloc or '').lower()
        allowed_hosts = {
            'youtube.com',
            'www.youtube.com',
            'm.youtube.com',
            'youtu.be',
            'drive.google.com',
            'docs.google.com',
        }
        if parsed.scheme not in {'http', 'https'} or host not in allowed_hosts:
            raise ValidationError(
                {
                    'submission_link': (
                        'Submission link must be a valid YouTube (youtube.com / youtu.be) '
                        'or Google Drive (drive.google.com) URL.'
                    )
                }
            )

    if event.registration_mode == Event.RegistrationMode.TEAM and len((team_name or '').strip()) < 2:
        raise ValidationError({'team_name': 'Team name is required (at least 2 characters).'})

    if not members_data:
        raise ValidationError({'members': 'At least one participant (the booking leader) is required.'})

    if event.registration_mode == Event.RegistrationMode.INDIVIDUAL:
        if len(members_data) != 1:
            raise ValidationError(
                {'members': f'{event.official_name} is an individual event (exactly 1 participant allowed).'}
            )
    else:
        if event.min_team_size is not None and len(members_data) < event.min_team_size:
            raise ValidationError(
                {'members': f'At least {event.min_team_size} team members are required.'}
            )
        if event.max_team_size is not None and len(members_data) > event.max_team_size:
            raise ValidationError(
                {'members': f'At most {event.max_team_size} team members are allowed.'}
            )

    seen_emails: set[str] = set()
    seen_phones: set[str] = set()
    leader_count = 0
    normalized_members: list[dict] = []

    for idx, raw_member in enumerate(members_data):
        email = (raw_member.get('email') or '').strip().lower()
        phone = normalize_phone(raw_member.get('phone') or '')
        full_name = (raw_member.get('full_name') or '').strip()
        college = (raw_member.get('college') or '').strip()

        if not full_name or not email or not phone or not college:
            raise ValidationError(
                {'members': f'Member {idx + 1} must include full name, email, phone, and college.'}
            )
        if len(college) < 2:
            raise ValidationError({'members': f'Member {idx + 1} college name is too short.'})
        if len(phone) < 10 or len(phone) > 15:
            raise ValidationError({'members': f'Member {idx + 1} phone number must have 10–15 digits.'})

        year_of_study = (raw_member.get('year_of_study') or '').strip()
        valid_years = {choice[0] for choice in BookingMember.YearOfStudy.choices}
        if year_of_study not in valid_years:
            raise ValidationError(
                {'members': f'Member {idx + 1} must specify Year of Study (I Year, II Year, III Year, or IV Year).'}
            )

        if email in seen_emails:
            raise ValidationError({'members': f'Duplicate member email in booking: {email}'})
        if phone in seen_phones:
            raise ValidationError({'members': 'Duplicate member phone number in booking.'})

        seen_emails.add(email)
        seen_phones.add(phone)

        is_leader = bool(raw_member.get('is_leader', idx == 0))
        if is_leader:
            leader_count += 1

        normalized_members.append({
            'full_name': full_name,
            'email': email,
            'phone': phone,
            'college': college,
            'department': (raw_member.get('department') or '').strip(),
            'year_of_study': year_of_study,
            'role_in_team': (raw_member.get('role_in_team') or '').strip(),
            'is_leader': is_leader,
        })

    if leader_count != 1:
        for i, m in enumerate(normalized_members):
            m['is_leader'] = i == 0

    if not event.allow_cross_college:
        colleges = {m['college'].lower() for m in normalized_members}
        if len(colleges) > 1:
            raise ValidationError(
                {'members': f'{event.official_name} requires all team members to belong to the same college.'}
            )

    # Prevent duplicate participant email across DIFFERENT active/confirmed/uncertain bookings in this event.
    # Runs strictly under Event.select_for_update() so concurrent registrations are serialized.
    if seen_emails:
        unresolved_for_member_booking = _unresolved_payment_exists_subquery('booking_id')
        email_q = reduce(operator.or_, (Q(email__iexact=e) for e in seen_emails))
        active_booking_q = (
            Q(booking__status__in=[Booking.Status.CONFIRMED, Booking.Status.PAYMENT_UNCERTAIN])
            | Q(booking__status=Booking.Status.PENDING_PAYMENT, booking__reservation_expires_at__gt=now)
            | (
                Q(booking__status__in=[Booking.Status.PENDING_PAYMENT, Booking.Status.PAYMENT_FAILED])
                & unresolved_for_member_booking
            )
        )
        conflict_qs = BookingMember.objects.filter(booking__event=event).filter(active_booking_q).filter(email_q)
        if exclude_booking_id is not None:
            conflict_qs = conflict_qs.exclude(booking_id=exclude_booking_id)

        conflict_email = conflict_qs.values_list('email', flat=True).first()
        if conflict_email:
            raise ValidationError(
                {
                    'members': (
                        f'{conflict_email} is already registered in an active or confirmed booking '
                        f'for {event.official_name}.'
                    )
                }
            )

    return normalized_members


def create_booking_with_members(
    *,
    leader,
    event_slug: str,
    team_name: str,
    submission_link: str,
    members_data: list[dict],
) -> Booking:
    from apps.payments.services import reconcile_stale_holds_for_event

    if not leader or not leader.is_authenticated:
        raise PermissionDenied('Authentication is required to create a booking.')
    if not leader.is_verified and not (leader.is_staff or leader.is_superuser):
        raise PermissionDenied('Verify your email OTP before creating a booking.')

    # Reconcile any stale payment-bearing reservations on this event strictly OUTSIDE DB locks first
    reconcile_stale_holds_for_event(event_slug=event_slug)

    now = timezone.now()

    with transaction.atomic():
        try:
            event = Event.objects.select_for_update().get(slug=event_slug, is_published=True)
        except Event.DoesNotExist as exc:
            raise ValidationError({'event_slug': 'Event not found or not published.'}) from exc

        assert_event_open_for_new_reservation(event, now)
        expire_conclusively_unpaid_holds_for_event(event, now)

        has_active = Booking.objects.filter(
            event=event,
            leader=leader,
            status__in=[
                Booking.Status.PENDING_PAYMENT,
                Booking.Status.PAYMENT_UNCERTAIN,
                Booking.Status.CONFIRMED,
            ],
        ).exists()
        if has_active:
            raise BookingConflictError(
                f'You already have an active or confirmed booking for {event.official_name}.'
            )

        normalized_members = _validate_and_normalize_roster(
            event=event,
            now=now,
            team_name=team_name,
            submission_link=submission_link,
            members_data=members_data,
        )

        if event.capacity is not None:
            requested_units = count_booking_capacity_units(
                booking_type=event.registration_mode,
                member_count=len(normalized_members),
                unit=event.capacity_unit,
            )
            occupied = count_occupied_capacity_units(event, now)
            if occupied + requested_units > event.capacity:
                unit_label = (
                    'participant seats'
                    if event.capacity_unit == Event.CapacityUnit.PARTICIPANTS
                    else 'booking slots'
                )
                raise BookingConflictError(
                    f'{event.official_name} does not have enough remaining {unit_label}.'
                )

        booking = Booking.objects.create(
            event=event,
            leader=leader,
            team_name=(team_name or '').strip() if event.registration_mode == Event.RegistrationMode.TEAM else '',
            booking_type=event.registration_mode,
            status=Booking.Status.PENDING_PAYMENT,
            amount_paise=event.fee_paise,
            currency=event.currency,
            submission_link=(submission_link or '').strip(),
            reservation_expires_at=now + timedelta(seconds=RESERVATION_HOLD_SECONDS),
        )

        BookingMember.objects.bulk_create(
            [BookingMember(booking=booking, **m) for m in normalized_members]
        )

        return booking


def update_unpaid_booking(
    *,
    booking_id,
    user,
    team_name: str,
    submission_link: str,
    members_data: list[dict],
) -> Booking:
    """
    Allow booking leader to edit team/member details while a valid 7.5-min reservation is active.
    Blocked once confirmed, uncertain/manual-review, or expired. Serialized via Event -> Booking lock.
    """
    from apps.payments.models import Payment

    meta = Booking.objects.values('id', 'event_id', 'leader_id').filter(pk=booking_id).first()
    if meta is None or meta['leader_id'] != user.id:
        raise Http404('Booking not found.')

    now = timezone.now()
    with transaction.atomic():
        event = Event.objects.select_for_update().get(pk=meta['event_id'])
        booking = Booking.objects.select_for_update().get(pk=booking_id)

        if booking.status == Booking.Status.CONFIRMED or Payment.objects.filter(
            booking=booking, status=Payment.Status.CAPTURED
        ).exists():
            raise BookingConflictError('Confirmed bookings cannot be edited.')

        if booking.status in {Booking.Status.PAYMENT_UNCERTAIN, Booking.Status.MANUAL_REVIEW_REQUIRED}:
            raise BookingConflictError(
                f'Booking cannot be edited while payment is in status {booking.status}.'
            )

        if (
            booking.status != Booking.Status.PENDING_PAYMENT
            or booking.reservation_expires_at is None
            or booking.reservation_expires_at <= now
        ):
            raise BookingConflictError(
                'Your temporary seat reservation has expired. Resume registration to obtain a fresh 7m 30s hold before editing.'
            )

        normalized_members = _validate_and_normalize_roster(
            event=event,
            now=now,
            team_name=team_name,
            submission_link=submission_link,
            members_data=members_data,
            exclude_booking_id=booking.pk,
        )

        if event.capacity is not None:
            requested_units = count_booking_capacity_units(
                booking_type=booking.booking_type,
                member_count=len(normalized_members),
                unit=event.capacity_unit,
            )
            occupied_others = count_occupied_capacity_units(event, now, exclude_booking_id=booking.pk)
            if occupied_others + requested_units > event.capacity:
                unit_label = (
                    'participant seats'
                    if event.capacity_unit == Event.CapacityUnit.PARTICIPANTS
                    else 'booking slots'
                )
                raise BookingConflictError(
                    f'{event.official_name} does not have enough remaining {unit_label} for this team size.'
                )

        booking.team_name = (team_name or '').strip() if booking.booking_type == Event.RegistrationMode.TEAM else ''
        booking.submission_link = (submission_link or '').strip()
        booking.save(update_fields=['team_name', 'submission_link', 'updated_at'])

        booking.members.all().delete()
        BookingMember.objects.bulk_create(
            [BookingMember(booking=booking, **m) for m in normalized_members]
        )

    return (
        Booking.objects.select_related('event', 'ticket')
        .prefetch_related('members', 'payments', 'order_attempts', 'event__assigned_coordinators')
        .get(pk=booking_id)
    )


def resume_booking_reservation(
    *,
    booking_id,
    user,
    team_name: str | None = None,
    submission_link: str | None = None,
    members_data: list[dict] | None = None,
) -> Booking:
    """
    Resume an EXPIRED or PAYMENT_FAILED registration with saved (or newly edited) details,
    running a fresh registration-window & capacity check before issuing a new 7.5-minute hold.
    """
    from apps.payments.models import Payment, PaymentOrderAttempt
    from apps.payments.services import reconcile_single_booking_outside_lock

    meta = (
        Booking.objects.select_related('event')
        .values('id', 'event_id', 'event__slug', 'leader_id')
        .filter(pk=booking_id)
        .first()
    )
    if meta is None or meta['leader_id'] != user.id:
        raise Http404('Booking not found.')

    # Always resolve any existing Razorpay order/attempt outside locks first
    reconcile_single_booking_outside_lock(booking_id=booking_id)

    now = timezone.now()
    with transaction.atomic():
        event = Event.objects.select_for_update().get(pk=meta['event_id'])
        booking = Booking.objects.select_for_update().get(pk=booking_id)

        if booking.status == Booking.Status.CONFIRMED:
            return booking
        if booking.status in {Booking.Status.PAYMENT_UNCERTAIN, Booking.Status.MANUAL_REVIEW_REQUIRED}:
            raise BookingConflictError(
                f'Booking is in {booking.status} awaiting payment resolution and cannot be re-reserved.'
            )
        if booking.status == Booking.Status.PENDING_PAYMENT and booking.reservation_expires_at and booking.reservation_expires_at > now:
            return booking

        # If an order was somehow still open/uncertain, do not issue a duplicate hold
        if Payment.objects.filter(
            booking=booking, status__in=[Payment.Status.CREATED, Payment.Status.AUTHORIZED]
        ).exists() or PaymentOrderAttempt.objects.filter(
            booking=booking, status__in=[PaymentOrderAttempt.Status.IN_PROGRESS, PaymentOrderAttempt.Status.AMBIGUOUS]
        ).exists():
            raise BookingConflictError(
                'An earlier payment attempt is still being verified with Razorpay. Please refresh in a moment.'
            )

        assert_event_open_for_new_reservation(event, now)
        expire_conclusively_unpaid_holds_for_event(event, now)

        has_other_active = (
            Booking.objects.filter(
                event=event,
                leader=user,
                status__in=[
                    Booking.Status.PENDING_PAYMENT,
                    Booking.Status.PAYMENT_UNCERTAIN,
                    Booking.Status.CONFIRMED,
                ],
            )
            .exclude(pk=booking.pk)
            .exists()
        )
        if has_other_active:
            raise BookingConflictError(
                f'You already have another active or confirmed booking for {event.official_name}.'
            )

        effective_team_name = booking.team_name if team_name is None else team_name
        effective_link = booking.submission_link if submission_link is None else submission_link
        if members_data is None:
            effective_members = [
                {
                    'full_name': m.full_name,
                    'email': m.email,
                    'phone': m.phone,
                    'college': m.college,
                    'department': m.department,
                    'year_of_study': m.year_of_study,
                    'role_in_team': m.role_in_team,
                    'is_leader': m.is_leader,
                }
                for m in booking.members.all()
            ]
        else:
            effective_members = members_data

        normalized_members = _validate_and_normalize_roster(
            event=event,
            now=now,
            team_name=effective_team_name,
            submission_link=effective_link,
            members_data=effective_members,
            exclude_booking_id=booking.pk,
        )

        if event.capacity is not None:
            requested_units = count_booking_capacity_units(
                booking_type=booking.booking_type,
                member_count=len(normalized_members),
                unit=event.capacity_unit,
            )
            occupied = count_occupied_capacity_units(event, now, exclude_booking_id=booking.pk)
            if occupied + requested_units > event.capacity:
                unit_label = (
                    'participant seats'
                    if event.capacity_unit == Event.CapacityUnit.PARTICIPANTS
                    else 'booking slots'
                )
                raise BookingConflictError(
                    f'{event.official_name} does not have enough remaining {unit_label}.'
                )

        booking.team_name = (effective_team_name or '').strip() if booking.booking_type == Event.RegistrationMode.TEAM else ''
        booking.submission_link = (effective_link or '').strip()
        booking.amount_paise = event.fee_paise
        booking.currency = event.currency
        booking.status = Booking.Status.PENDING_PAYMENT
        booking.reservation_generation = (booking.reservation_generation or 1) + 1
        booking.reservation_expires_at = now + timedelta(seconds=RESERVATION_HOLD_SECONDS)
        booking.save(
            update_fields=[
                'team_name',
                'submission_link',
                'amount_paise',
                'currency',
                'status',
                'reservation_generation',
                'reservation_expires_at',
                'updated_at',
            ]
        )

        if members_data is not None:
            booking.members.all().delete()
            BookingMember.objects.bulk_create(
                [BookingMember(booking=booking, **m) for m in normalized_members]
            )

    return (
        Booking.objects.select_related('event', 'ticket')
        .prefetch_related('members', 'payments', 'order_attempts', 'event__assigned_coordinators')
        .get(pk=booking_id)
    )
