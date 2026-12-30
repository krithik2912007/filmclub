from typing import Any
from django.db import IntegrityError, connection, transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied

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

    for _attempt in range(2):
        ticket_code = generate_ticket_code()
        nonce = generate_ticket_nonce()
        payload = build_qr_payload(
            ticket_code=ticket_code,
            booking_id=str(booking.id),
            nonce=nonce,
        )
        try:
            with transaction.atomic():
                return Ticket.objects.create(
                    booking=booking,
                    ticket_code=ticket_code,
                    nonce=nonce,
                    token_hash=hash_qr_payload(payload),
                )
        except IntegrityError:
            existing = Ticket.objects.filter(booking=booking).first()
            if existing is not None:
                return existing

    raise IntegrityError('Failed to create unique ticket after retry.')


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
    allowed_event_ids: list[int] | None = None,
) -> dict[str, Any]:
    """Read-only verification preview for gate volunteers and scoped coordinators before atomic admission."""
    clean_gate_slug = (event_slug or '').strip()
    event_filter = _resolve_event_filter(clean_gate_slug)
    if allowed_event_ids is not None and clean_gate_slug:
        if event_filter is None or event_filter.id not in allowed_event_ids:
            raise PermissionDenied('You are not assigned to manage check-in for this event.')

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
    if allowed_event_ids is not None and ticket.booking.event_id not in allowed_event_ids:
        raise PermissionDenied('You are not assigned to view or scan tickets for this event.')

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
    allowed_event_ids: list[int] | None = None,
) -> tuple[dict[str, Any], int]:
    """
    Atomically verify and consume one QR ticket (whole team or individual) using FOR UPDATE locking.
    Returns (response_payload, http_status_code) and always persists a CheckInLog record.
    """
    clean_gate_slug = (event_slug or '').strip()
    event_filter = _resolve_event_filter(clean_gate_slug)
    if allowed_event_ids is not None and clean_gate_slug:
        if event_filter is None or event_filter.id not in allowed_event_ids:
            raise PermissionDenied('You are not assigned to admit attendees for this event.')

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
        if allowed_event_ids is not None and ticket.booking.event_id not in allowed_event_ids:
            raise PermissionDenied('You are not assigned to admit attendees for this event.')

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


def get_checkin_stats(*, allowed_event_ids: list[int] | None = None) -> dict[str, Any]:
    # Single SQL statement guarantees consistent MVCC snapshot across bookings, tickets, and members.
    # Preserves existing scope (published events only, or coordinator-assigned events) and unified counting rules.
    if allowed_event_ids is not None and len(allowed_event_ids) == 0:
        return {'events': [], 'recent_logs': []}

    event_filter_sql = ''
    extra_params: list[Any] = []
    if allowed_event_ids is not None:
        placeholders = ','.join(['%s'] * len(allowed_event_ids))
        event_filter_sql = f' AND e.id IN ({placeholders})'
        extra_params.extend(allowed_event_ids)

    sql = f"""
        SELECT
            e.slug,
            e.official_name,
            e.code,
            COALESCE(stats.confirmed_bookings, 0) AS confirmed_bookings,
            COALESCE(stats.checked_in_tickets, 0) AS checked_in_tickets,
            COALESCE(stats.confirmed_participants, 0) AS confirmed_participants,
            COALESCE(stats.checked_in_participants, 0) AS checked_in_participants
        FROM events_event e
        LEFT JOIN (
            SELECT
                bb.event_id,
                COUNT(*) AS confirmed_bookings,
                COUNT(*) FILTER (WHERE t.status = %s) AS checked_in_tickets,
                COALESCE(SUM(
                    CASE
                        WHEN bb.booking_type = %s THEN 1
                        ELSE GREATEST(1, COALESCE(bm.cnt, 0))
                    END
                ), 0) AS confirmed_participants,
                COALESCE(SUM(
                    CASE
                        WHEN t.status = %s THEN
                            CASE
                                WHEN bb.booking_type = %s THEN 1
                                ELSE GREATEST(1, COALESCE(bm.cnt, 0))
                            END
                        ELSE 0
                    END
                ), 0) AS checked_in_participants
            FROM bookings_booking bb
            LEFT JOIN tickets_ticket t ON t.booking_id = bb.id
            LEFT JOIN (
                SELECT booking_id, COUNT(*) AS cnt
                FROM bookings_bookingmember
                GROUP BY booking_id
            ) bm ON bm.booking_id = bb.id
            WHERE bb.status = %s
            GROUP BY bb.event_id
        ) stats ON stats.event_id = e.id
        WHERE e.is_published = TRUE{event_filter_sql}
        ORDER BY e.display_order, e.id
    """
    params = [
        Ticket.Status.USED,
        Event.RegistrationMode.INDIVIDUAL,
        Ticket.Status.USED,
        Event.RegistrationMode.INDIVIDUAL,
        Booking.Status.CONFIRMED,
        *extra_params,
    ]
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        rows = cursor.fetchall()

    logs_qs = CheckInLog.objects.select_related('scanner', 'ticket__booking__event', 'event_filter')
    if allowed_event_ids is not None:
        logs_qs = logs_qs.filter(
            Q(ticket__booking__event_id__in=allowed_event_ids)
            | Q(ticket__isnull=True, event_filter_id__in=allowed_event_ids)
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
        for log in logs_qs[:20]
    ]

    return {
        'events': [
            {
                'slug': slug,
                'official_name': official_name,
                'code': code,
                'confirmed_bookings': int(confirmed_bookings),
                'checked_in_tickets': int(checked_in_tickets),
                'remaining': max(0, int(confirmed_bookings) - int(checked_in_tickets)),
                'confirmed_participants': int(confirmed_participants),
                'checked_in_participants': int(checked_in_participants),
            }
            for (
                slug,
                official_name,
                code,
                confirmed_bookings,
                checked_in_tickets,
                confirmed_participants,
                checked_in_participants,
            ) in rows
        ],
        'recent_logs': recent_logs,
    }