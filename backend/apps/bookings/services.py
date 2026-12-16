import re
from datetime import timedelta
from urllib.parse import urlparse
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.events.models import Event
from .models import Booking, BookingMember


class BookingConflictError(Exception):
    """Raised when capacity is full or an active booking already exists for this leader/event."""


def normalize_phone(raw: str) -> str:
    digits = re.sub(r'\D', '', raw or '')
    if len(digits) > 10 and digits.startswith('91'):
        return digits[-10:]
    return digits


def create_booking_with_members(
    *,
    leader,
    event_slug: str,
    team_name: str,
    submission_link: str,
    members_data: list[dict],
) -> Booking:
    if not leader or not leader.is_authenticated:
        raise PermissionDenied('Authentication is required to create a booking.')
    if not leader.is_verified and not (leader.is_staff or leader.is_superuser):
        raise PermissionDenied('Verify your email OTP before creating a booking.')

    now = timezone.now()

    with transaction.atomic():
        try:
            event = Event.objects.select_for_update().get(slug=event_slug, is_published=True)
        except Event.DoesNotExist as exc:
            raise ValidationError({'event_slug': 'Event not found or not published.'}) from exc

        if not event.is_registration_open:
            raise ValidationError({'event_slug': 'Registrations are currently closed for this event.'})
        if event.registration_opens_at and now < event.registration_opens_at:
            raise ValidationError({'event_slug': 'Registrations have not opened yet.'})
        if event.registration_closes_at and now > event.registration_closes_at:
            raise ValidationError({'event_slug': 'Registrations for this event have closed.'})

        # Expire stale pending reservations for this event before checking active slots
        Booking.objects.filter(
            event=event,
            status=Booking.Status.PENDING_PAYMENT,
            reservation_expires_at__lte=now,
        ).update(status=Booking.Status.EXPIRED, updated_at=now)

        # Prevent duplicate active booking for same leader + same event
        has_active = Booking.objects.filter(
            event=event,
            leader=leader,
            status__in=[Booking.Status.PENDING_PAYMENT, Booking.Status.CONFIRMED],
        ).exists()
        if has_active:
            raise BookingConflictError(
                f'You already have an active or confirmed booking for {event.official_name}.'
            )

        # Enforce hard capacity only when organizers configured capacity
        if event.capacity is not None:
            occupied = Booking.objects.filter(event=event).filter(
                Q(status=Booking.Status.CONFIRMED)
                | Q(status=Booking.Status.PENDING_PAYMENT, reservation_expires_at__gt=now)
            ).count()
            if occupied >= event.capacity:
                raise BookingConflictError(f'{event.official_name} has reached full capacity.')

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

        # Validate team size rules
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
                raise ValidationError({'members': f'Duplicate member phone number in booking.'})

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

        # Authoritative fee snapshot calculated server-side
        booking = Booking.objects.create(
            event=event,
            leader=leader,
            team_name=(team_name or '').strip() if event.registration_mode == Event.RegistrationMode.TEAM else '',
            booking_type=event.registration_mode,
            status=Booking.Status.PENDING_PAYMENT,
            amount_paise=event.fee_paise,
            currency=event.currency,
            submission_link=(submission_link or '').strip(),
            reservation_expires_at=now + timedelta(minutes=15),
        )

        BookingMember.objects.bulk_create(
            [BookingMember(booking=booking, **m) for m in normalized_members]
        )

        return booking
