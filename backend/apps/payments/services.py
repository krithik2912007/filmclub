import hashlib
import json
from datetime import timedelta
from typing import Any
from django.db import IntegrityError, transaction
from django.db.models import Count, Q, Sum
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.audit.services import log_audit_event
from apps.bookings.models import Booking
from apps.bookings.services import BookingConflictError
from apps.events.models import Event
from apps.notifications.services import enqueue_booking_confirmation_email, enqueue_refund_email
from apps.tickets.models import Ticket
from apps.tickets.services import issue_ticket_for_booking

from .gateway import (
    create_razorpay_order,
    create_razorpay_refund,
    fetch_order_payments,
    get_razorpay_credentials,
    verify_checkout_signature,
    verify_webhook_signature,
)
from .models import Payment, WebhookEvent


class PaymentVerificationError(Exception):
    """Raised when Razorpay signature or payload verification fails."""


def _count_other_occupied_slots(event: Event, exclude_booking_id, now) -> int:
    return (
        Booking.objects.filter(event=event)
        .exclude(pk=exclude_booking_id)
        .filter(
            Q(status=Booking.Status.CONFIRMED)
            | Q(status=Booking.Status.PENDING_PAYMENT, reservation_expires_at__gt=now)
        )
        .count()
    )


def _confirm_locked_booking(
    *,
    event: Event,
    booking: Booking,
    payment: Payment | None,
    razorpay_payment_id: str | None = None,
    razorpay_signature: str = '',
    method: str = '',
    raw_payload: dict[str, Any] | None = None,
    actor=None,
    source: str = 'checkout',
) -> tuple[Booking, Payment | None]:
    """
    Confirm a locked booking after server-side payment verification or free-event check.
    Assumes caller holds FOR UPDATE locks in Event -> Booking -> Payment order.
    """
    now = timezone.now()

    if booking.status == Booking.Status.CONFIRMED and (payment is None or payment.status == Payment.Status.CAPTURED):
        return booking, payment

    if payment is not None:
        if payment.amount_paise != booking.amount_paise or payment.currency != booking.currency:
            raise PaymentVerificationError('Payment amount or currency mismatch against authoritative booking.')

    # Verify seat capacity against other confirmed or active pending reservations
    if event.capacity is not None:
        occupied_by_others = _count_other_occupied_slots(event, booking.pk, now)
        if occupied_by_others >= event.capacity:
            if payment is not None:
                payment.status = Payment.Status.REFUND_PENDING
                if razorpay_payment_id:
                    payment.razorpay_payment_id = razorpay_payment_id
                if razorpay_signature:
                    payment.razorpay_signature = razorpay_signature
                if method:
                    payment.method = method
                if raw_payload is not None:
                    payment.raw_payload = raw_payload
                payment.failure_reason = 'Capacity exhausted before late payment confirmation.'
                payment.verified_at = now
                payment.save()

            booking.status = Booking.Status.REFUND_PENDING
            booking.save(update_fields=['status', 'updated_at'])

            log_audit_event(
                actor=actor,
                action='PAYMENT_CAPACITY_CONFLICT_REFUND_PENDING',
                target_type='Booking',
                target_id=str(booking.id),
                reason=f'Event {event.slug} full during {source} confirmation.',
                metadata={
                    'booking_ref': booking.booking_ref,
                    'razorpay_payment_id': razorpay_payment_id or '',
                    'amount_paise': booking.amount_paise,
                },
            )
            return booking, payment

    if payment is not None:
        payment.status = Payment.Status.CAPTURED
        if razorpay_payment_id:
            payment.razorpay_payment_id = razorpay_payment_id
        if razorpay_signature:
            payment.razorpay_signature = razorpay_signature
        if method:
            payment.method = method
        if raw_payload is not None:
            payment.raw_payload = raw_payload
        payment.verified_at = now
        payment.failure_reason = ''
        payment.save()

    booking.status = Booking.Status.CONFIRMED
    booking.confirmed_at = booking.confirmed_at or now
    booking.reservation_expires_at = None
    booking.save(update_fields=['status', 'confirmed_at', 'reservation_expires_at', 'updated_at'])

    ticket = issue_ticket_for_booking(booking)
    enqueue_booking_confirmation_email(booking=booking, ticket=ticket)

    log_audit_event(
        actor=actor,
        action='BOOKING_CONFIRMED',
        target_type='Booking',
        target_id=str(booking.id),
        reason=f'Booking confirmed via {source}.',
        metadata={
            'booking_ref': booking.booking_ref,
            'event_slug': event.slug,
            'amount_paise': booking.amount_paise,
            'razorpay_order_id': payment.razorpay_order_id if payment else '',
            'razorpay_payment_id': razorpay_payment_id or '',
            'ticket_code': ticket.ticket_code,
        },
    )
    return booking, payment


def create_order_for_booking(*, booking_id, user) -> dict[str, Any]:
    """Create or reuse an authoritative Razorpay order for the booking leader."""
    if not user or not user.is_authenticated:
        raise PermissionDenied('Authentication is required.')

    key_id, _ = get_razorpay_credentials()
    now = timezone.now()

    try:
        meta = Booking.objects.values('id', 'event_id', 'leader_id').get(pk=booking_id)
    except Booking.DoesNotExist as exc:
        raise ValidationError({'booking_id': 'Booking not found.'}) from exc

    if meta['leader_id'] != user.id:
        raise PermissionDenied('You do not own this booking.')

    with transaction.atomic():
        event = Event.objects.select_for_update().get(pk=meta['event_id'])
        booking = Booking.objects.select_for_update().get(pk=meta['id'])

        if booking.status == Booking.Status.CONFIRMED:
            raise BookingConflictError('This booking is already confirmed.')
        if booking.status in {Booking.Status.CANCELLED, Booking.Status.REFUNDED, Booking.Status.REFUND_PENDING}:
            raise ValidationError({'booking_id': f'Booking cannot be paid in status {booking.status}.'})
        if booking.amount_paise <= 0:
            raise ValidationError({'booking_id': 'Free bookings do not require a payment order. Use free-confirm.'})

        # Check capacity if booking reservation expired or previously failed
        needs_slot_revalidation = (
            booking.status != Booking.Status.PENDING_PAYMENT
            or booking.reservation_expires_at is None
            or booking.reservation_expires_at <= now
        )
        if needs_slot_revalidation:
            if event.capacity is not None:
                occupied = _count_other_occupied_slots(event, booking.pk, now)
                if occupied >= event.capacity:
                    booking.status = Booking.Status.EXPIRED
                    booking.save(update_fields=['status', 'updated_at'])
                    raise BookingConflictError(f'{event.official_name} has reached full capacity.')
            booking.status = Booking.Status.PENDING_PAYMENT
            booking.reservation_expires_at = now + timedelta(minutes=15)
            booking.save(update_fields=['status', 'reservation_expires_at', 'updated_at'])

        # Reuse recent open Razorpay order if amount matches
        existing_order = (
            Payment.objects.select_for_update()
            .filter(
                booking=booking,
                status=Payment.Status.CREATED,
                amount_paise=booking.amount_paise,
                currency=booking.currency,
                created_at__gte=now - timedelta(minutes=10),
            )
            .order_by('-created_at')
            .first()
        )

        if existing_order is None:
            gw_order = create_razorpay_order(
                amount_paise=booking.amount_paise,
                currency=booking.currency,
                receipt=booking.booking_ref,
                notes={
                    'booking_id': str(booking.id),
                    'booking_ref': booking.booking_ref,
                    'event_slug': event.slug,
                },
            )
            order_id = gw_order.get('id')
            if not order_id:
                raise PaymentVerificationError('Razorpay did not return a valid order id.')

            existing_order = Payment.objects.create(
                booking=booking,
                razorpay_order_id=order_id,
                amount_paise=booking.amount_paise,
                currency=booking.currency,
                status=Payment.Status.CREATED,
                raw_payload=gw_order,
            )

        leader_member = booking.members.filter(is_leader=True).first()
        return {
            'key_id': key_id,
            'razorpay_order_id': existing_order.razorpay_order_id,
            'amount_paise': booking.amount_paise,
            'currency': booking.currency,
            'booking_id': str(booking.id),
            'booking_ref': booking.booking_ref,
            'event_name': event.official_name,
            'reservation_expires_at': booking.reservation_expires_at,
            'prefill': {
                'name': leader_member.full_name if leader_member else user.full_name,
                'email': leader_member.email if leader_member else user.email,
                'contact': leader_member.phone if leader_member else user.phone,
            },
        }


def verify_and_confirm_checkout_payment(
    *,
    user,
    razorpay_order_id: str,
    razorpay_payment_id: str,
    razorpay_signature: str,
) -> tuple[Booking, Payment]:
    """Verify Razorpay Checkout callback HMAC signature and confirm the booking atomically."""
    if not user or not user.is_authenticated:
        raise PermissionDenied('Authentication is required.')

    is_valid = verify_checkout_signature(
        razorpay_order_id=razorpay_order_id,
        razorpay_payment_id=razorpay_payment_id,
        razorpay_signature=razorpay_signature,
    )
    if not is_valid:
        raise PaymentVerificationError('Invalid Razorpay payment signature.')

    try:
        meta = (
            Payment.objects.select_related('booking')
            .values('id', 'booking_id', 'booking__event_id', 'booking__leader_id')
            .get(razorpay_order_id=razorpay_order_id)
        )
    except Payment.DoesNotExist as exc:
        raise ValidationError({'razorpay_order_id': 'Payment order not found.'}) from exc

    if meta['booking__leader_id'] != user.id:
        raise PermissionDenied('You do not own this payment order.')

    with transaction.atomic():
        event = Event.objects.select_for_update().get(pk=meta['booking__event_id'])
        booking = Booking.objects.select_for_update().get(pk=meta['booking_id'])
        payment = Payment.objects.select_for_update().get(pk=meta['id'])

        booking, updated_payment = _confirm_locked_booking(
            event=event,
            booking=booking,
            payment=payment,
            razorpay_payment_id=razorpay_payment_id,
            razorpay_signature=razorpay_signature,
            actor=user,
            source='checkout_verify',
        )
        return booking, updated_payment


def confirm_free_booking(*, booking_id, user) -> Booking:
    """Confirm a zero-fee event booking server-side under Event -> Booking row locks."""
    if not user or not user.is_authenticated:
        raise PermissionDenied('Authentication is required.')

    try:
        meta = Booking.objects.values('id', 'event_id', 'leader_id').get(pk=booking_id)
    except Booking.DoesNotExist as exc:
        raise ValidationError({'booking_id': 'Booking not found.'}) from exc

    if meta['leader_id'] != user.id:
        raise PermissionDenied('You do not own this booking.')

    with transaction.atomic():
        event = Event.objects.select_for_update().get(pk=meta['event_id'])
        booking = Booking.objects.select_for_update().get(pk=meta['id'])

        if booking.amount_paise != 0 or event.fee_paise != 0:
            raise ValidationError({'booking_id': 'Paid bookings require Razorpay payment verification.'})

        confirmed_booking, _ = _confirm_locked_booking(
            event=event,
            booking=booking,
            payment=None,
            actor=user,
            source='free_confirm',
        )
        if confirmed_booking.status == Booking.Status.REFUND_PENDING:
            raise BookingConflictError(f'{event.official_name} has reached full capacity.')
        return confirmed_booking


def handle_razorpay_webhook(
    *,
    raw_body: bytes,
    signature: str,
    header_event_id: str | None = None,
) -> dict[str, Any]:
    """Verify Razorpay webhook signature and process payment events idempotently."""
    if not verify_webhook_signature(raw_body=raw_body, signature=signature):
        raise PaymentVerificationError('Invalid webhook signature.')

    try:
        payload = json.loads(raw_body.decode('utf-8'))
    except Exception as exc:
        raise ValidationError({'payload': 'Invalid JSON webhook body.'}) from exc

    event_type = payload.get('event') or 'unknown'
    event_id = (header_event_id or '').strip() or hashlib.sha256(raw_body).hexdigest()

    payment_entity = (
        payload.get('payload', {}).get('payment', {}).get('entity')
        or {}
    )
    order_entity = (
        payload.get('payload', {}).get('order', {}).get('entity')
        or {}
    )
    payment_order_id = (payment_entity.get('order_id') or '').strip()
    entity_order_id = (order_entity.get('id') or '').strip()
    order_id = payment_order_id or entity_order_id
    razorpay_payment_id = (payment_entity.get('id') or '').strip()

    with transaction.atomic():
        try:
            webhook_record, created = WebhookEvent.objects.get_or_create(
                event_id=event_id,
                defaults={
                    'event_type': event_type,
                    'signature': signature,
                    'payload': payload,
                },
            )
        except IntegrityError:
            webhook_record = WebhookEvent.objects.get(event_id=event_id)
            created = False

        webhook_record = WebhookEvent.objects.select_for_update().get(pk=webhook_record.pk)
        if not created and webhook_record.processed:
            return {'status': 'duplicate', 'event_id': event_id, 'event_type': event_type}

        if not order_id:
            webhook_record.processed = True
            webhook_record.processed_at = timezone.now()
            webhook_record.processing_error = 'No razorpay order_id present in payload.'
            webhook_record.save(update_fields=['processed', 'processed_at', 'processing_error'])
            return {'status': 'ignored', 'event_id': event_id, 'event_type': event_type}

        try:
            meta = (
                Payment.objects.select_related('booking')
                .values('id', 'booking_id', 'booking__event_id')
                .get(razorpay_order_id=order_id)
            )
        except Payment.DoesNotExist:
            webhook_record.processed = True
            webhook_record.processed_at = timezone.now()
            webhook_record.processing_error = f'Order {order_id} not found locally.'
            webhook_record.save(update_fields=['processed', 'processed_at', 'processing_error'])
            return {'status': 'ignored', 'event_id': event_id, 'event_type': event_type}

        event = Event.objects.select_for_update().get(pk=meta['booking__event_id'])
        booking = Booking.objects.select_for_update().get(pk=meta['booking_id'])
        payment = Payment.objects.select_for_update().get(pk=meta['id'])

        if payment_order_id and entity_order_id and payment_order_id != entity_order_id:
            webhook_record.processed = True
            webhook_record.processed_at = timezone.now()
            webhook_record.processing_error = 'Mismatched payment.order_id and order.id in payload.'
            webhook_record.save(update_fields=['processed', 'processed_at', 'processing_error'])
            return {'status': 'rejected_mismatch', 'event_id': event_id}

        notes = {}
        if isinstance(order_entity.get('notes'), dict):
            notes.update(order_entity['notes'])
        if isinstance(payment_entity.get('notes'), dict):
            notes.update(payment_entity['notes'])
        note_booking_id = str(notes.get('booking_id') or '').strip()
        note_booking_ref = str(notes.get('booking_ref') or '').strip()
        if (note_booking_id and note_booking_id != str(booking.id)) or (
            note_booking_ref and note_booking_ref != booking.booking_ref
        ):
            webhook_record.processed = True
            webhook_record.processed_at = timezone.now()
            webhook_record.processing_error = 'Booking association mismatch in webhook notes.'
            webhook_record.save(update_fields=['processed', 'processed_at', 'processing_error'])
            log_audit_event(
                actor=None,
                action='WEBHOOK_BOOKING_MISMATCH',
                target_type='Payment',
                target_id=str(payment.id),
                reason=webhook_record.processing_error,
                metadata={'event_id': event_id, 'order_id': order_id},
            )
            return {'status': 'rejected_mismatch', 'event_id': event_id}

        if event_type in {'payment.captured', 'order.paid'}:
            paid_amount = (
                payment_entity.get('amount')
                if payment_entity and payment_entity.get('amount') is not None
                else order_entity.get('amount_paid')
            )
            paid_currency = (
                payment_entity.get('currency')
                if payment_entity and payment_entity.get('currency')
                else order_entity.get('currency')
            )
            if paid_amount is None or int(paid_amount) != payment.amount_paise:
                webhook_record.processed = True
                webhook_record.processed_at = timezone.now()
                webhook_record.processing_error = (
                    f'Amount mismatch: expected {payment.amount_paise}, got {paid_amount}.'
                )
                webhook_record.save(update_fields=['processed', 'processed_at', 'processing_error'])
                log_audit_event(
                    actor=None,
                    action='WEBHOOK_AMOUNT_MISMATCH',
                    target_type='Payment',
                    target_id=str(payment.id),
                    reason=webhook_record.processing_error,
                    metadata={'event_id': event_id, 'order_id': order_id},
                )
                return {'status': 'rejected_mismatch', 'event_id': event_id}

            if not paid_currency or paid_currency != payment.currency:
                webhook_record.processed = True
                webhook_record.processed_at = timezone.now()
                webhook_record.processing_error = (
                    f'Currency mismatch: expected {payment.currency}, got {paid_currency}.'
                )
                webhook_record.save(update_fields=['processed', 'processed_at', 'processing_error'])
                return {'status': 'rejected_mismatch', 'event_id': event_id}

            _confirm_locked_booking(
                event=event,
                booking=booking,
                payment=payment,
                razorpay_payment_id=razorpay_payment_id or payment.razorpay_payment_id,
                method=payment_entity.get('method', ''),
                raw_payload=payload,
                actor=None,
                source=f'webhook:{event_type}',
            )
        elif event_type == 'payment.failed':
            if payment.status not in {Payment.Status.CAPTURED, Payment.Status.REFUND_PENDING, Payment.Status.REFUNDED}:
                payment.status = Payment.Status.FAILED
                payment.razorpay_payment_id = razorpay_payment_id or payment.razorpay_payment_id
                payment.failure_reason = (
                    payment_entity.get('error_description')
                    or payment_entity.get('error_reason')
                    or 'Payment failed at gateway.'
                )
                payment.raw_payload = payload
                payment.save()
                if booking.status == Booking.Status.PENDING_PAYMENT:
                    booking.status = Booking.Status.PAYMENT_FAILED
                    booking.save(update_fields=['status', 'updated_at'])

        webhook_record.processed = True
        webhook_record.processed_at = timezone.now()
        webhook_record.save(update_fields=['processed', 'processed_at'])

        return {'status': 'processed', 'event_id': event_id, 'event_type': event_type}


def reconcile_pending_payments(*, older_than_minutes: int = 5) -> dict[str, int]:
    """
    Reconcile unfinished local orders against Razorpay Orders API and expire stale holds.
    Returns counts of confirmed, expired, and checked orders.
    """
    now = timezone.now()
    cutoff = now - timedelta(minutes=max(0, older_than_minutes))

    candidates = list(
        Payment.objects.select_related('booking')
        .filter(
            status__in=[Payment.Status.CREATED, Payment.Status.AUTHORIZED],
            created_at__lte=cutoff,
            booking__status__in=[
                Booking.Status.PENDING_PAYMENT,
                Booking.Status.PAYMENT_FAILED,
                Booking.Status.EXPIRED,
            ],
        )
        .values_list('id', 'booking_id', 'booking__event_id', 'razorpay_order_id')
    )

    stats = {'checked': 0, 'confirmed': 0, 'refund_pending': 0, 'expired': 0, 'errors': 0}

    for payment_id, booking_id, event_id, order_id in candidates:
        stats['checked'] += 1
        try:
            gw_payments = fetch_order_payments(order_id)
        except Exception:
            stats['errors'] += 1
            continue

        captured = next(
            (
                item
                for item in gw_payments
                if item.get('status') == 'captured'
            ),
            None,
        )

        with transaction.atomic():
            event = Event.objects.select_for_update().get(pk=event_id)
            booking = Booking.objects.select_for_update().get(pk=booking_id)
            payment = Payment.objects.select_for_update().get(pk=payment_id)

            if captured:
                if (
                    int(captured.get('amount', -1)) == payment.amount_paise
                    and captured.get('currency') == payment.currency
                ):
                    updated_booking, _ = _confirm_locked_booking(
                        event=event,
                        booking=booking,
                        payment=payment,
                        razorpay_payment_id=captured.get('id'),
                        method=captured.get('method', ''),
                        raw_payload=captured,
                        actor=None,
                        source='reconciliation',
                    )
                    if updated_booking.status == Booking.Status.CONFIRMED:
                        stats['confirmed'] += 1
                    elif updated_booking.status == Booking.Status.REFUND_PENDING:
                        stats['refund_pending'] += 1
                continue

            if (
                booking.status == Booking.Status.PENDING_PAYMENT
                and booking.reservation_expires_at
                and booking.reservation_expires_at <= now
            ):
                booking.status = Booking.Status.EXPIRED
                booking.save(update_fields=['status', 'updated_at'])
                stats['expired'] += 1

    return stats


def issue_booking_refund(*, booking_id, actor, reason: str) -> Booking:
    """
    Process a refund for a confirmed or refund-pending booking, revoke its ticket if present,
    and log both AuditLog and transactional EmailOutbox records.
    """
    clean_reason = (reason or '').strip()
    if len(clean_reason) < 3:
        raise ValidationError({'reason': 'A clear refund reason (at least 3 characters) is required.'})

    try:
        meta = Booking.objects.values('id', 'event_id').get(pk=booking_id)
    except Booking.DoesNotExist as exc:
        raise ValidationError({'booking_id': 'Booking not found.'}) from exc

    with transaction.atomic():
        Event.objects.select_for_update().get(pk=meta['event_id'])
        booking = Booking.objects.select_for_update().get(pk=meta['id'])

        if booking.status == Booking.Status.REFUNDED:
            raise BookingConflictError('This booking has already been refunded.')
        if booking.status not in {Booking.Status.CONFIRMED, Booking.Status.REFUND_PENDING}:
            raise ValidationError(
                {'booking_id': f'Cannot refund booking in status {booking.status}.'}
            )

        payment = (
            Payment.objects.select_for_update()
            .filter(
                booking=booking,
                status__in=[Payment.Status.CAPTURED, Payment.Status.REFUND_PENDING],
            )
            .order_by('-created_at')
            .first()
        )

        refund_ref = 'FREE-BOOKING-REVOKED'
        if booking.amount_paise > 0:
            if not payment or not payment.razorpay_payment_id:
                raise ValidationError({'booking_id': 'No captured Razorpay payment ID found to refund.'})
            gw_refund = create_razorpay_refund(
                razorpay_payment_id=payment.razorpay_payment_id,
                amount_paise=payment.amount_paise,
                notes={
                    'booking_ref': booking.booking_ref,
                    'reason': clean_reason[:120],
                    'actor': getattr(actor, 'email', 'admin'),
                },
            )
            refund_ref = str(gw_refund.get('id') or f'rfnd_{payment.razorpay_payment_id}')
            payment.status = Payment.Status.REFUNDED
            payment.raw_payload = {'refund': gw_refund, 'previous': payment.raw_payload}
            payment.save(update_fields=['status', 'raw_payload', 'updated_at'])

        booking.status = Booking.Status.REFUNDED
        booking.save(update_fields=['status', 'updated_at'])

        Ticket.objects.filter(booking=booking).update(
            status=Ticket.Status.REVOKED,
            revoked_reason=f'Refunded: {clean_reason}'[:255],
        )

        log_audit_event(
            actor=actor,
            action='BOOKING_REFUNDED',
            target_type='Booking',
            target_id=str(booking.id),
            reason=clean_reason,
            metadata={
                'booking_ref': booking.booking_ref,
                'amount_paise': booking.amount_paise,
                'refund_id': refund_ref,
            },
        )
        enqueue_refund_email(booking=booking, refund_id=refund_ref, reason=clean_reason)
        return booking


def get_finance_summary() -> dict[str, Any]:
    now = timezone.now()
    totals = Booking.objects.aggregate(
        total_revenue_paise=Sum('amount_paise', filter=Q(status=Booking.Status.CONFIRMED)),
        refunded_paise=Sum('amount_paise', filter=Q(status=Booking.Status.REFUNDED)),
        refund_pending_paise=Sum('amount_paise', filter=Q(status=Booking.Status.REFUND_PENDING)),
        confirmed_count=Count('id', filter=Q(status=Booking.Status.CONFIRMED)),
        pending_count=Count(
            'id',
            filter=Q(status=Booking.Status.PENDING_PAYMENT, reservation_expires_at__gt=now),
        ),
        refund_pending_count=Count('id', filter=Q(status=Booking.Status.REFUND_PENDING)),
        refunded_count=Count('id', filter=Q(status=Booking.Status.REFUNDED)),
    )

    events = (
        Event.objects.all()
        .annotate(
            confirmed_count=Count('bookings', filter=Q(bookings__status=Booking.Status.CONFIRMED)),
            revenue_paise=Sum(
                'bookings__amount_paise',
                filter=Q(bookings__status=Booking.Status.CONFIRMED),
            ),
            refund_pending_count=Count(
                'bookings',
                filter=Q(bookings__status=Booking.Status.REFUND_PENDING),
            ),
        )
        .order_by('display_order', 'id')
    )

    return {
        'total_revenue_paise': totals['total_revenue_paise'] or 0,
        'total_revenue_rupees': (totals['total_revenue_paise'] or 0) // 100,
        'refunded_paise': totals['refunded_paise'] or 0,
        'refund_pending_paise': totals['refund_pending_paise'] or 0,
        'confirmed_count': totals['confirmed_count'] or 0,
        'pending_count': totals['pending_count'] or 0,
        'refund_pending_count': totals['refund_pending_count'] or 0,
        'refunded_count': totals['refunded_count'] or 0,
        'events': [
            {
                'slug': ev.slug,
                'official_name': ev.official_name,
                'registration_mode': ev.registration_mode,
                'capacity': ev.capacity,
                'fee_rupees': ev.fee_rupees,
                'confirmed_count': ev.confirmed_count,
                'revenue_rupees': (ev.revenue_paise or 0) // 100,
                'refund_pending_count': ev.refund_pending_count,
            }
            for ev in events
        ],
    }