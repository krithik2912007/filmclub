from typing import Any
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.utils import timezone

from apps.audit.services import log_audit_event
from apps.bookings.models import Booking
from apps.events.models import Event

from .models import (
    CheckInLog,
    Ticket,
    build_qr_payload,
    generate_ticket_code,
    generate_ticket_nonce,
    hash_qr_payload,
)


def issue_ticket_for_booking(booking: Booking) -> Ticket:
    """
    Create or retrieve the single opaque QR ticket for a confirmed booking.
    Must be called when booking.status == CONFIRMED (typically inside payment lock).
    """
    if booking.status != Booking.Status.CONFIRMED:
        raise ValueError('Tickets can only be issued for confirmed bookings.')

    existing = Ticket.objects.filter(booking=booking).first()
    if existing is not None:
        return existing

    ticket_code = generate_ticket_code()
    nonce = generate_ticket_nonce()
    payload = build_qr_payload(
        ticket_code=ticket_code,
        booking_id=str(booking.id),
        nonce=nonce,
    )
    try:
        return Ticket.objects.create(
            booking=booking,
            ticket_code=ticket_code,
            nonce=nonce,
            token_hash=hash_qr_payload(payload),
        )
    except IntegrityError:
        return Ticket.objects.get(booking=booking)


def _find_ticket_id(*, qr_payload: str = '', ticket_code: str = '') -> tuple[Any | None, str]:
    raw_qr = (qr_payload or '').strip()
    raw_code = (ticket_code or '').strip().upper()

    if raw_qr:
        digest = hash_qr_payload(raw_qr)
        ticket_id = Ticket.objects.filter(token_hash=digest).values_list('id', flat=True).first()
        return ticket_id, raw_qr[:20]

    if raw_code:
        # Allow staff lookup by FF27-TKT-XXXXXX or FF27-XXXXXX booking_ref
        ticket_id = (
            Ticket.objects.filter(Q(ticket_code=raw_code) | Q(booking__booking_ref=raw_code))
            .values_list('id', flat=True)
            .first()
        )
        return ticket_id, raw_code[:20]

    return None, ''


def _resolve_event_filter(event_slug: str | None) -> Event | None:
    slug = (event_slug or '').strip()
    if not slug:
        return None
    return Event.objects.filter(slug=slug).first()


def _serialize_ticket_brief(ticket: Ticket) -> dict[str, Any]:
    booking = ticket.booking
    members = list(booking.members.all())
    leader = next((m for m in members if m.is_leader), members[0] if members else None)
    return {
        'ticket_id': str(ticket.id),
        'ticket_code': ticket.ticket_code,
        'status': ticket.status,
        'issued_at': ticket.issued_at,
        'checked_in_at': ticket.checked_in_at,
        'checked_in_by_email': ticket.checked_in_by.email if ticket.checked_in_by else None,
        'booking_ref': booking.booking_ref,
        'booking_status': booking.status,
        'booking_type': booking.booking_type,
        'team_name': booking.team_name,
        'event_slug': booking.event.slug,
        'event_name': booking.event.official_name,
        'event_code': booking.event.code,
        'admit_count': 1 if booking.booking_type == 'INDIVIDUAL' else max(1, len(members)),
        'lead_name': leader.full_name if leader else '',
        'college': leader.college if leader else '',
        'members': [
            {
                'full_name': m.full_name,
                'email': m.email,
                'phone': m.phone,
                'college': m.college,
                'department': m.department,
                'year_of_study': m.year_of_study,
                'is_leader': m.is_leader,
            }
            for m in members
        ],
    }


def lookup_ticket_for_checkin(
    *,
    qr_payload: str = '',
    ticket_code: str = '',
    event_slug: str = '',
) -> dict[str, Any]:
    """Read-only verification preview for gate volunteers before atomic admission."""
    clean_gate_slug = (event_slug or '').strip()
    event_filter = _resolve_event_filter(clean_gate_slug)
    if clean_gate_slug and event_filter is None:
        return {
            'found': False,
            'outcome': CheckInLog.Outcome.INVALID_EVENT,
            'message': f'Unknown gate event filter "{clean_gate_slug}".',
            'ticket': None,
        }

    ticket_id, _ = _find_ticket_id(qr_payload=qr_payload, ticket_code=ticket_code)
    if not ticket_id:
        return {
            'found': False,
            'outcome': CheckInLog.Outcome.UNKNOWN_TOKEN,
            'message': 'No ticket matches this QR pass or code.',
            'ticket': None,
        }

    ticket = (
        Ticket.objects.select_related('booking', 'booking__event', 'checked_in_by')
        .prefetch_related('booking__members')
        .get(pk=ticket_id)
    )
    brief = _serialize_ticket_brief(ticket)

    if event_filter and ticket.booking.event_id != event_filter.id:
        return {
            'found': True,
            'outcome': CheckInLog.Outcome.INVALID_EVENT,
            'message': (
                f'Wrong event gate: pass belongs to {ticket.booking.event.official_name}, '
                f'not {event_filter.official_name}.'
            ),
            'ticket': brief,
        }

    if ticket.booking.status != Booking.Status.CONFIRMED:
        return {
            'found': True,
            'outcome': CheckInLog.Outcome.NOT_CONFIRMED,
            'message': f'Booking status is {ticket.booking.status}, not CONFIRMED.',
            'ticket': brief,
        }

    if ticket.status == Ticket.Status.REVOKED:
        return {
            'found': True,
            'outcome': CheckInLog.Outcome.REVOKED,
            'message': ticket.revoked_reason or 'This pass has been revoked.',
            'ticket': brief,
        }

    if ticket.status == Ticket.Status.USED:
        return {
            'found': True,
            'outcome': CheckInLog.Outcome.ALREADY_USED,
            'message': 'Already checked in earlier. Duplicate entry blocked.',
            'ticket': brief,
        }

    return {
        'found': True,
        'outcome': 'READY_TO_ADMIT',
        'message': f'Valid pass — ready to admit {brief["admit_count"]} participant(s).',
        'ticket': brief,
    }


def admit_ticket_atomically(
    *,
    scanner,
    qr_payload: str = '',
    ticket_code: str = '',
    event_slug: str = '',
) -> tuple[dict[str, Any], int]:
    """
    Atomically verify and consume one QR ticket (whole team or individual) using FOR UPDATE locking.
    Returns (response_payload, http_status_code) and always persists a CheckInLog record.
    """
    clean_gate_slug = (event_slug or '').strip()
    event_filter = _resolve_event_filter(clean_gate_slug)
    ticket_id, scanned_ref = _find_ticket_id(qr_payload=qr_payload, ticket_code=ticket_code)

    if clean_gate_slug and event_filter is None:
        msg = f'Unknown gate event filter "{clean_gate_slug}".'
        CheckInLog.objects.create(
            ticket=None,
            scanner=scanner,
            event_filter=None,
            scanned_ref=scanned_ref,
            outcome=CheckInLog.Outcome.INVALID_EVENT,
            details=msg[:255],
        )
        return (
            {
                'admitted': False,
                'outcome': CheckInLog.Outcome.INVALID_EVENT,
                'message': msg,
                'ticket': None,
            },
            400,
        )

    if not ticket_id:
        CheckInLog.objects.create(
            ticket=None,
            scanner=scanner,
            event_filter=event_filter,
            scanned_ref=scanned_ref,
            outcome=CheckInLog.Outcome.UNKNOWN_TOKEN,
            details='Token or ticket code not found.',
        )
        return (
            {
                'admitted': False,
                'outcome': CheckInLog.Outcome.UNKNOWN_TOKEN,
                'message': 'Invalid or unrecognized QR pass.',
                'ticket': None,
            },
            404,
        )

    now = timezone.now()

    with transaction.atomic():
        ticket = (
            Ticket.objects.select_for_update()
            .select_related('booking', 'booking__event')
            .prefetch_related('booking__members')
            .get(pk=ticket_id)
        )
        brief = _serialize_ticket_brief(ticket)

        if event_filter and ticket.booking.event_id != event_filter.id:
            msg = f'Pass belongs to {ticket.booking.event.official_name}, not {event_filter.official_name}.'
            CheckInLog.objects.create(
                ticket=ticket,
                scanner=scanner,
                event_filter=event_filter,
                scanned_ref=ticket.ticket_code,
                outcome=CheckInLog.Outcome.INVALID_EVENT,
                details=msg[:255],
            )
            return (
                {
                    'admitted': False,
                    'outcome': CheckInLog.Outcome.INVALID_EVENT,
                    'message': msg,
                    'ticket': brief,
                },
                400,
            )

        if ticket.booking.status != Booking.Status.CONFIRMED:
            msg = f'Booking is {ticket.booking.status} (not confirmed).'
            CheckInLog.objects.create(
                ticket=ticket,
                scanner=scanner,
                event_filter=event_filter,
                scanned_ref=ticket.ticket_code,
                outcome=CheckInLog.Outcome.NOT_CONFIRMED,
                details=msg[:255],
            )
            return (
                {
                    'admitted': False,
                    'outcome': CheckInLog.Outcome.NOT_CONFIRMED,
                    'message': msg,
                    'ticket': brief,
                },
                409,
            )

        if ticket.status == Ticket.Status.REVOKED:
            msg = ticket.revoked_reason or 'Ticket has been revoked.'
            CheckInLog.objects.create(
                ticket=ticket,
                scanner=scanner,
                event_filter=event_filter,
                scanned_ref=ticket.ticket_code,
                outcome=CheckInLog.Outcome.REVOKED,
                details=msg[:255],
            )
            return (
                {
                    'admitted': False,
                    'outcome': CheckInLog.Outcome.REVOKED,
                    'message': msg,
                    'ticket': brief,
                },
                409,
            )

        if ticket.status == Ticket.Status.USED:
            msg = f'Pass {ticket.ticket_code} was already checked in.'
            CheckInLog.objects.create(
                ticket=ticket,
                scanner=scanner,
                event_filter=event_filter,
                scanned_ref=ticket.ticket_code,
                outcome=CheckInLog.Outcome.ALREADY_USED,
                details=msg[:255],
            )
            return (
                {
                    'admitted': False,
                    'outcome': CheckInLog.Outcome.ALREADY_USED,
                    'message': msg,
                    'ticket': brief,
                },
                409,
            )

        ticket.status = Ticket.Status.USED
        ticket.checked_in_at = now
        ticket.checked_in_by = scanner
        ticket.save(update_fields=['status', 'checked_in_at', 'checked_in_by'])

        msg = f'Admitted {brief["admit_count"]} participant(s) for {ticket.booking.event.official_name}.'
        CheckInLog.objects.create(
            ticket=ticket,
            scanner=scanner,
            event_filter=event_filter,
            scanned_ref=ticket.ticket_code,
            outcome=CheckInLog.Outcome.ADMITTED,
            details=msg[:255],
        )
        log_audit_event(
            actor=scanner,
            action='TICKET_CHECKED_IN',
            target_type='Ticket',
            target_id=str(ticket.id),
            reason=msg,
            metadata={
                'ticket_code': ticket.ticket_code,
                'booking_ref': ticket.booking.booking_ref,
                'event_slug': ticket.booking.event.slug,
                'admit_count': brief['admit_count'],
            },
        )
        return (
            {
                'admitted': True,
                'outcome': CheckInLog.Outcome.ADMITTED,
                'message': msg,
                'ticket': _serialize_ticket_brief(ticket),
            },
            200,
        )


def get_checkin_stats() -> dict[str, Any]:
    events = (
        Event.objects.filter(is_published=True)
        .annotate(
            confirmed_bookings=Count(
                'bookings',
                filter=Q(bookings__status=Booking.Status.CONFIRMED),
                distinct=True,
            ),
            checked_in_tickets=Count(
                'bookings__ticket',
                filter=Q(bookings__ticket__status=Ticket.Status.USED),
                distinct=True,
            ),
        )
        .order_by('display_order', 'id')
    )

    recent_logs = [
        {
            'id': log.id,
            'scanned_ref': log.scanned_ref,
            'outcome': log.outcome,
            'details': log.details,
            'scanner_email': log.scanner.email if log.scanner else None,
            'event_name': (
                log.ticket.booking.event.official_name
                if log.ticket
                else (log.event_filter.official_name if log.event_filter else '')
            ),
            'created_at': log.created_at,
        }
        for log in CheckInLog.objects.select_related('scanner', 'ticket__booking__event', 'event_filter')[:20]
    ]

    return {
        'events': [
            {
                'slug': ev.slug,
                'official_name': ev.official_name,
                'code': ev.code,
                'confirmed_bookings': ev.confirmed_bookings,
                'checked_in_tickets': ev.checked_in_tickets,
                'remaining': max(0, ev.confirmed_bookings - ev.checked_in_tickets),
            }
            for ev in events
        ],
        'recent_logs': recent_logs,
    }