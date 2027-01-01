import hashlib
import http.client
import json
import logging
import socket
import time
import uuid
from datetime import timedelta
from typing import Any
from django.db import IntegrityError, connections, transaction
from django.db.models import Count, Exists, F, OuterRef, Q, Sum
from django.http import Http404
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.audit.services import log_audit_event
from common.observability import sanitize_log_text
from apps.bookings.models import Booking
from apps.bookings.services import (
    BookingConflictError,
    RESERVATION_HOLD_SECONDS,
    assert_event_open_for_new_reservation,
    count_booking_capacity_units,
    count_occupied_capacity_units,
    expire_conclusively_unpaid_holds_for_event,
)
from apps.events.models import Event
from apps.notifications.services import enqueue_booking_confirmation_email
from apps.tickets.services import issue_ticket_for_booking

from .gateway import (
    GatewayConfigurationError,
    GatewayRequestError,
    create_razorpay_order,
    fetch_order_payments,
    fetch_orders_by_receipt,
    get_razorpay_credentials,
    verify_checkout_signature,
    verify_webhook_signature,
)
from .models import FinancialEvent, Payment, PaymentOrderAttempt, ReconciliationRun, WebhookEvent

logger = logging.getLogger('filmfest.payments.services')
PAYMENT_RECONCILE_ADVISORY_LOCK_KEY = 2027012202


class PaymentVerificationError(Exception):
    """Raised when Razorpay signature or payload verification fails."""


def _booking_demand_units(booking: Booking, event: Event) -> int:
    if event.capacity_unit == Event.CapacityUnit.BOOKINGS:
        return 1
    return count_booking_capacity_units(
        booking_type=booking.booking_type,
        member_count=booking.members.count(),
        unit=event.capacity_unit,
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
    dispatch_email_after_commit: bool = True,
) -> tuple[Booking, Payment | None]:
    """
    Confirm a locked booking after server-side payment verification or free-event check.
    Caller must hold FOR UPDATE locks in Event -> Booking -> Payment order.
    Enforces single CAPTURED payment per booking, prevents overbooking, and never initiates refunds.
    """
    now = timezone.now()

    existing_captured = (
        Payment.objects.select_for_update()
        .filter(booking=booking, status=Payment.Status.CAPTURED)
        .order_by('created_at')
        .first()
    )
    if existing_captured is not None:
        if payment is not None and existing_captured.pk != payment.pk:
            # A second Razorpay order was captured for an already-confirmed booking: flag manual review.
            if payment.status != Payment.Status.MANUAL_REVIEW:
                payment.status = Payment.Status.MANUAL_REVIEW
                if razorpay_payment_id:
                    payment.razorpay_payment_id = razorpay_payment_id
                if razorpay_signature:
                    payment.razorpay_signature = razorpay_signature
                if method:
                    payment.method = method
                if raw_payload is not None:
                    payment.raw_payload = raw_payload
                payment.failure_reason = 'Duplicate payment captured for already-confirmed booking.'
                payment.verified_at = now
                payment.save()
                log_audit_event(
                    actor=actor,
                    action='DUPLICATE_PAYMENT_CAPTURED_MANUAL_REVIEW',
                    target_type='Booking',
                    target_id=str(booking.id),
                    reason=f'Duplicate captured payment detected via {source}; single confirmed booking preserved.',
                    metadata={
                        'booking_ref': booking.booking_ref,
                        'primary_order_id': existing_captured.razorpay_order_id,
                        'duplicate_order_id': payment.razorpay_order_id,
                        'duplicate_payment_id': razorpay_payment_id or '',
                        'amount_paise': payment.amount_paise,
                    },
                )
        return booking, existing_captured

    if booking.status == Booking.Status.CONFIRMED:
        return booking, payment

    if booking.status == Booking.Status.MANUAL_REVIEW_REQUIRED:
        if payment is not None:
            payment.status = Payment.Status.MANUAL_REVIEW
            if razorpay_payment_id:
                payment.razorpay_payment_id = razorpay_payment_id
            if razorpay_signature:
                payment.razorpay_signature = razorpay_signature
            if method:
                payment.method = method
            if raw_payload is not None:
                payment.raw_payload = raw_payload
            payment.failure_reason = 'Payment received on booking already flagged for manual review.'
            payment.verified_at = now
            payment.save()
        return booking, payment

    # Stale reservation generation or previously FAILED payment must NEVER confirm a booking
    if payment is not None and (
        payment.reservation_generation != booking.reservation_generation
        or payment.status == Payment.Status.FAILED
    ):
        mismatch_reason = (
            'Captured payment belongs to an earlier reservation generation or failed attempt.'
        )
        if payment.status != Payment.Status.MANUAL_REVIEW:
            payment.status = Payment.Status.MANUAL_REVIEW
            if razorpay_payment_id and not Payment.objects.filter(
                razorpay_payment_id=razorpay_payment_id
            ).exclude(pk=payment.pk).exists():
                payment.razorpay_payment_id = razorpay_payment_id
            if razorpay_signature:
                payment.razorpay_signature = razorpay_signature
            if method:
                payment.method = method
            if raw_payload is not None:
                payment.raw_payload = raw_payload
            payment.failure_reason = mismatch_reason
            payment.verified_at = now
            payment.save()
        if booking.status != Booking.Status.CONFIRMED:
            booking.status = Booking.Status.MANUAL_REVIEW_REQUIRED
            booking.save(update_fields=['status', 'updated_at'])
        log_audit_event(
            actor=actor,
            action='STALE_GENERATION_PAYMENT_CAPTURED_MANUAL_REVIEW',
            target_type='Booking',
            target_id=str(booking.id),
            reason=f'Stale/failed payment capture blocked during {source}.',
            metadata={
                'booking_ref': booking.booking_ref,
                'razorpay_order_id': payment.razorpay_order_id,
                'razorpay_payment_id': razorpay_payment_id or '',
                'payment_generation': payment.reservation_generation,
                'booking_generation': booking.reservation_generation,
                'amount_paise': payment.amount_paise,
            },
        )
        return booking, payment

    if payment is not None:
        if payment.amount_paise != booking.amount_paise or payment.currency != booking.currency:
            raise PaymentVerificationError('Payment amount or currency mismatch against authoritative booking.')

    # Conclusively expired or failed bookings must not automatically regain capacity on late callbacks
    if booking.status in {Booking.Status.EXPIRED, Booking.Status.PAYMENT_FAILED}:
        if payment is not None:
            payment.status = Payment.Status.MANUAL_REVIEW
            if razorpay_payment_id:
                payment.razorpay_payment_id = razorpay_payment_id
            if razorpay_signature:
                payment.razorpay_signature = razorpay_signature
            if method:
                payment.method = method
            if raw_payload is not None:
                payment.raw_payload = raw_payload
            payment.failure_reason = (
                f'Late payment captured after booking transitioned to {booking.status}.'
            )
            payment.verified_at = now
            payment.save()
            booking.status = Booking.Status.MANUAL_REVIEW_REQUIRED
            booking.save(update_fields=['status', 'updated_at'])
            log_audit_event(
                actor=actor,
                action='PAYMENT_LATE_CAPTURED_MANUAL_REVIEW',
                target_type='Booking',
                target_id=str(booking.id),
                reason=f'Late {source} capture arrived after reservation expired/failed.',
                metadata={
                    'booking_ref': booking.booking_ref,
                    'razorpay_payment_id': razorpay_payment_id or '',
                    'amount_paise': booking.amount_paise,
                },
            )
        return booking, payment

    # Verify capacity excluding this booking's own active/uncertain reservation
    if event.capacity is not None:
        needed_units = _booking_demand_units(booking, event)
        occupied_by_others = count_occupied_capacity_units(
            event,
            now,
            exclude_booking_id=booking.pk,
        )
        if occupied_by_others + needed_units > event.capacity:
            if payment is not None:
                payment.status = Payment.Status.MANUAL_REVIEW
                if razorpay_payment_id:
                    payment.razorpay_payment_id = razorpay_payment_id
                if razorpay_signature:
                    payment.razorpay_signature = razorpay_signature
                if method:
                    payment.method = method
                if raw_payload is not None:
                    payment.raw_payload = raw_payload
                payment.failure_reason = 'Capacity exhausted before payment confirmation completed.'
                payment.verified_at = now
                payment.save()

            booking.status = Booking.Status.MANUAL_REVIEW_REQUIRED
            booking.save(update_fields=['status', 'updated_at'])

            log_audit_event(
                actor=actor,
                action='PAYMENT_CAPACITY_CONFLICT_MANUAL_REVIEW',
                target_type='Booking',
                target_id=str(booking.id),
                reason=f'Event {event.slug} capacity conflict during {source} confirmation.',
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
        try:
            with transaction.atomic():
                payment.save()
        except IntegrityError:
            # Savepoint rolled back cleanly; inspect exact constraint collision in healthy atomic tx.
            payment.refresh_from_db()
            existing_winner = (
                Payment.objects.select_for_update()
                .filter(booking=booking, status=Payment.Status.CAPTURED)
                .order_by('created_at')
                .first()
            )
            colliding_pay = (
                Payment.objects.filter(razorpay_payment_id=razorpay_payment_id)
                .exclude(pk=payment.pk)
                .first()
                if razorpay_payment_id
                else None
            )
            payment.status = Payment.Status.MANUAL_REVIEW
            if colliding_pay is None and razorpay_payment_id:
                payment.razorpay_payment_id = razorpay_payment_id
            if razorpay_signature:
                payment.razorpay_signature = razorpay_signature
            if method:
                payment.method = method
            if raw_payload is not None:
                payment.raw_payload = raw_payload
            payment.verified_at = now
            payment.failure_reason = (
                f'Database uniqueness conflict on capture (payment_id={razorpay_payment_id or ""}).'
            )
            payment.save()

            if existing_winner is not None and existing_winner.pk != payment.pk:
                log_audit_event(
                    actor=actor,
                    action='DUPLICATE_PAYMENT_CAPTURED_MANUAL_REVIEW',
                    target_type='Booking',
                    target_id=str(booking.id),
                    reason=f'Constraint collision on capture via {source}; existing confirmed booking preserved.',
                    metadata={
                        'booking_ref': booking.booking_ref,
                        'primary_order_id': existing_winner.razorpay_order_id,
                        'duplicate_order_id': payment.razorpay_order_id,
                        'duplicate_payment_id': razorpay_payment_id or '',
                    },
                )
                return booking, existing_winner

            if booking.status != Booking.Status.CONFIRMED:
                booking.status = Booking.Status.MANUAL_REVIEW_REQUIRED
                booking.save(update_fields=['status', 'updated_at'])
            log_audit_event(
                actor=actor,
                action='PAYMENT_CONSTRAINT_CONFLICT_MANUAL_REVIEW',
                target_type='Booking',
                target_id=str(booking.id),
                reason=f'Uniqueness constraint conflict during {source}; routed safely to MANUAL_REVIEW.',
                metadata={
                    'booking_ref': booking.booking_ref,
                    'razorpay_order_id': payment.razorpay_order_id,
                    'razorpay_payment_id': razorpay_payment_id or '',
                },
            )
            return booking, payment

    booking.status = Booking.Status.CONFIRMED
    booking.confirmed_at = booking.confirmed_at or now
    booking.reservation_expires_at = None
    booking.save(update_fields=['status', 'confirmed_at', 'reservation_expires_at', 'updated_at'])

    ticket = issue_ticket_for_booking(booking)
    enqueue_booking_confirmation_email(
        booking=booking,
        ticket=ticket,
        dispatch_after_commit=dispatch_email_after_commit,
    )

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


def _recover_ambiguous_attempt_outside_lock(
    attempt_id,
    booking_id,
    event_id,
    idempotency_key: str,
    amount_paise: int,
    currency: str,
    reservation_generation: int = 1,
) -> tuple[str | None, bool]:
    """
    Query Razorpay Orders API by receipt outside DB locks to recover lost order creations.
    Returns (recovered_order_id, gateway_error_occurred). Never drops protection on outage.
    """
    try:
        orders = fetch_orders_by_receipt(idempotency_key)
    except Exception as exc:
        now_err = timezone.now()
        err_cls = exc.classification if isinstance(exc, GatewayRequestError) else type(exc).__name__.upper()
        with transaction.atomic():
            Event.objects.select_for_update().get(pk=event_id)
            booking = Booking.objects.select_for_update().get(pk=booking_id)
            PaymentOrderAttempt.objects.filter(
                pk=attempt_id,
                status__in=[PaymentOrderAttempt.Status.IN_PROGRESS, PaymentOrderAttempt.Status.AMBIGUOUS],
            ).update(
                status=PaymentOrderAttempt.Status.AMBIGUOUS,
                recovery_attempts=F('recovery_attempts') + 1,
                last_error_classification=err_cls[:64],
                last_recovery_at=now_err,
                error_message=f'Receipt recovery unavailable: {str(exc)[:350]}',
                updated_at=now_err,
            )
            if (
                booking.status == Booking.Status.PENDING_PAYMENT
                and booking.reservation_expires_at
                and booking.reservation_expires_at <= now_err
            ):
                booking.status = Booking.Status.PAYMENT_UNCERTAIN
                booking.save(update_fields=['status', 'updated_at'])
        return None, True

    if not orders:
        now_empty = timezone.now()
        with transaction.atomic():
            PaymentOrderAttempt.objects.filter(
                pk=attempt_id,
                status__in=[PaymentOrderAttempt.Status.IN_PROGRESS, PaymentOrderAttempt.Status.AMBIGUOUS],
            ).update(
                status=PaymentOrderAttempt.Status.FAILED,
                recovery_attempts=F('recovery_attempts') + 1,
                last_error_classification='NO_GATEWAY_ORDER_FOR_RECEIPT',
                last_recovery_at=now_empty,
                error_message='No order found at Razorpay for ambiguous receipt.',
                updated_at=now_empty,
            )
        return None, False

    gw_order = orders[0]
    recovered_order_id = (gw_order.get('id') or '').strip()
    if not recovered_order_id:
        now_invalid = timezone.now()
        with transaction.atomic():
            PaymentOrderAttempt.objects.filter(
                pk=attempt_id,
                status__in=[PaymentOrderAttempt.Status.IN_PROGRESS, PaymentOrderAttempt.Status.AMBIGUOUS],
            ).update(
                recovery_attempts=F('recovery_attempts') + 1,
                last_error_classification='MALFORMED_RECOVERY_ORDER',
                last_recovery_at=now_invalid,
                updated_at=now_invalid,
            )
        return None, False

    now_ok = timezone.now()
    with transaction.atomic():
        Event.objects.select_for_update().get(pk=event_id)
        booking = Booking.objects.select_for_update().get(pk=booking_id)
        attempt_obj = PaymentOrderAttempt.objects.select_for_update().get(pk=attempt_id)
        Payment.objects.get_or_create(
            razorpay_order_id=recovered_order_id,
            defaults={
                'booking': booking,
                'amount_paise': amount_paise,
                'currency': currency,
                'status': Payment.Status.CREATED,
                'reservation_generation': attempt_obj.reservation_generation or reservation_generation,
                'raw_payload': gw_order,
            },
        )
        attempt_obj.status = PaymentOrderAttempt.Status.SUCCEEDED
        attempt_obj.razorpay_order_id = recovered_order_id
        attempt_obj.recovery_attempts = (attempt_obj.recovery_attempts or 0) + 1
        attempt_obj.last_recovery_at = now_ok
        attempt_obj.error_message = ''
        attempt_obj.save(
            update_fields=[
                'status',
                'razorpay_order_id',
                'recovery_attempts',
                'last_recovery_at',
                'error_message',
                'updated_at',
            ]
        )
    return recovered_order_id, False


def reconcile_single_booking_outside_lock(*, booking_id) -> dict[str, Any]:
    """
    Safely reconcile ambiguous order attempts and unresolved CREATED/AUTHORIZED payments
    for a single booking WITHOUT holding DB locks during Razorpay HTTP calls.
    Never releases capacity while an existing Razorpay order can still be paid upstream.
    """
    now = timezone.now()
    stats: dict[str, Any] = {
        'confirmed': 0,
        'manual_review': 0,
        'uncertain': 0,
        'expired': 0,
        'recovered_orders': 0,
        'errors': 0,
        'error_classifications': [],
    }

    booking_meta = (
        Booking.objects.values('id', 'event_id', 'status', 'reservation_expires_at', 'reservation_generation')
        .filter(pk=booking_id)
        .first()
    )
    if not booking_meta or booking_meta['status'] == Booking.Status.CONFIRMED:
        return stats

    attempts = list(
        PaymentOrderAttempt.objects.filter(
            Q(status=PaymentOrderAttempt.Status.AMBIGUOUS)
            | Q(status=PaymentOrderAttempt.Status.IN_PROGRESS, expires_at__lte=now),
            booking_id=booking_id,
        )
        .values('id', 'idempotency_key', 'amount_paise', 'currency', 'razorpay_order_id', 'reservation_generation')
    )
    for att in attempts:
        if not att['razorpay_order_id']:
            recovered, err = _recover_ambiguous_attempt_outside_lock(
                att['id'],
                booking_id,
                booking_meta['event_id'],
                att['idempotency_key'],
                att['amount_paise'],
                att['currency'],
                att['reservation_generation'],
            )
            if err:
                stats['errors'] += 1
                err_cls = (
                    PaymentOrderAttempt.objects.filter(pk=att['id'])
                    .values_list('last_error_classification', flat=True)
                    .first()
                )
                if err_cls:
                    stats['error_classifications'].append(err_cls)
            if recovered:
                stats['recovered_orders'] += 1

    open_payments = list(
        Payment.objects.filter(
            booking_id=booking_id,
            status__in=[Payment.Status.CREATED, Payment.Status.AUTHORIZED],
        )
        .order_by('-created_at')
        .values('id', 'razorpay_order_id')
    )

    for p_info in open_payments:
        order_id = p_info['razorpay_order_id']
        try:
            gw_payments = fetch_order_payments(order_id)
        except Exception as exc:
            stats['errors'] += 1
            err_cls = exc.classification if isinstance(exc, GatewayRequestError) else type(exc).__name__.upper()
            stats['error_classifications'].append(err_cls[:64])
            with transaction.atomic():
                event = Event.objects.select_for_update().get(pk=booking_meta['event_id'])
                booking = Booking.objects.select_for_update().get(pk=booking_id)
                if (
                    booking.status == Booking.Status.PENDING_PAYMENT
                    and booking.reservation_expires_at
                    and booking.reservation_expires_at <= timezone.now()
                ):
                    booking.status = Booking.Status.PAYMENT_UNCERTAIN
                    booking.save(update_fields=['status', 'updated_at'])
                    stats['uncertain'] += 1
            continue

        captured = next((item for item in gw_payments if item.get('status') == 'captured'), None)
        authorized = next((item for item in gw_payments if item.get('status') == 'authorized'), None)
        in_flight = next((item for item in gw_payments if item.get('status') == 'created'), None)

        with transaction.atomic():
            event = Event.objects.select_for_update().get(pk=booking_meta['event_id'])
            booking = Booking.objects.select_for_update().get(pk=booking_id)
            payment = Payment.objects.select_for_update().get(pk=p_info['id'])

            if payment.status in {Payment.Status.CAPTURED, Payment.Status.MANUAL_REVIEW, Payment.Status.FAILED}:
                continue

            if captured:
                raw_captured_amount = captured.get('amount')
                captured_currency = str(captured.get('currency') or '').strip()
                try:
                    captured_amount = int(raw_captured_amount)
                except (TypeError, ValueError):
                    captured_amount = -1

                if captured_amount == payment.amount_paise and captured_currency == payment.currency:
                    updated_booking, updated_payment = _confirm_locked_booking(
                        event=event,
                        booking=booking,
                        payment=payment,
                        razorpay_payment_id=captured.get('id'),
                        method=captured.get('method', ''),
                        raw_payload=captured,
                        actor=None,
                        source='reconciliation',
                    )
                    if updated_payment and updated_payment.status == Payment.Status.MANUAL_REVIEW:
                        stats['manual_review'] += 1
                    elif updated_booking.status == Booking.Status.CONFIRMED:
                        stats['confirmed'] += 1
                else:
                    # Captured payment amount/currency mismatch MUST NEVER be silently skipped.
                    # Move payment & non-confirmed booking to manual review and record an idempotent
                    # FinancialEvent + AuditLog without auto-confirming, refunding, or cancelling.
                    captured_id = str(captured.get('id') or '').strip()
                    mismatch_kind = (
                        'currency' if captured_amount == payment.amount_paise else 'amount'
                    )
                    mismatch_reason = (
                        f'Reconciliation captured {mismatch_kind} mismatch: gateway returned '
                        f'{captured_amount} {captured_currency or "UNKNOWN"}, expected '
                        f'{payment.amount_paise} {payment.currency}.'
                    )[:500]
                    now_mismatch = timezone.now()
                    if payment.status != Payment.Status.MANUAL_REVIEW:
                        payment.status = Payment.Status.MANUAL_REVIEW
                        if captured_id and not Payment.objects.filter(
                            razorpay_payment_id=captured_id
                        ).exclude(pk=payment.pk).exists():
                            payment.razorpay_payment_id = captured_id
                        if captured.get('method'):
                            payment.method = str(captured.get('method'))[:40]
                        payment.failure_reason = mismatch_reason
                        payment.raw_payload = captured
                        payment.verified_at = now_mismatch
                        payment.save()
                    if booking.status != Booking.Status.CONFIRMED and booking.status != Booking.Status.MANUAL_REVIEW_REQUIRED:
                        booking.status = Booking.Status.MANUAL_REVIEW_REQUIRED
                        booking.save(update_fields=['status', 'updated_at'])

                    ext_id = f'reconcile_mismatch:{payment.razorpay_order_id}:{captured_id or mismatch_kind}'[:120]
                    _, fe_created = FinancialEvent.objects.get_or_create(
                        external_event_id=ext_id,
                        defaults={
                            'payment': payment,
                            'booking': booking,
                            'event_type': f'reconciliation.{mismatch_kind}_mismatch',
                            'gateway_entity_id': captured_id[:64],
                            'razorpay_order_id': payment.razorpay_order_id,
                            'razorpay_payment_id': captured_id[:64],
                            'amount_paise': max(0, captured_amount) if captured_amount >= 0 else None,
                            'currency': captured_currency[:8],
                            'resolution_status': FinancialEvent.ResolutionStatus.UNRESOLVED,
                            'payment_status_snapshot': payment.status,
                            'summary': mismatch_reason,
                            'raw_metadata': {
                                'expected_amount_paise': payment.amount_paise,
                                'expected_currency': payment.currency,
                                'gateway_amount_paise': captured_amount if captured_amount >= 0 else None,
                                'gateway_currency': captured_currency[:8],
                                'booking_ref': booking.booking_ref,
                                'source': 'reconciliation',
                            },
                        },
                    )
                    if fe_created:
                        log_audit_event(
                            actor=None,
                            action=(
                                'RECONCILIATION_CURRENCY_MISMATCH_MANUAL_REVIEW'
                                if mismatch_kind == 'currency'
                                else 'RECONCILIATION_AMOUNT_MISMATCH_MANUAL_REVIEW'
                            ),
                            target_type='Booking',
                            target_id=str(booking.id),
                            reason=mismatch_reason[:255],
                            metadata={
                                'booking_ref': booking.booking_ref,
                                'razorpay_order_id': payment.razorpay_order_id,
                                'razorpay_payment_id': captured_id,
                                'expected_amount_paise': payment.amount_paise,
                                'expected_currency': payment.currency,
                                'gateway_amount_paise': captured_amount if captured_amount >= 0 else None,
                                'gateway_currency': captured_currency[:8],
                                'external_event_id': ext_id,
                            },
                        )
                        stats['manual_review'] += 1
                continue

            if authorized or in_flight:
                if authorized:
                    payment.status = Payment.Status.AUTHORIZED
                    payment.razorpay_payment_id = authorized.get('id') or payment.razorpay_payment_id
                    payment.raw_payload = authorized
                    payment.save(update_fields=['status', 'razorpay_payment_id', 'raw_payload', 'updated_at'])
                if (
                    booking.status == Booking.Status.PENDING_PAYMENT
                    and booking.reservation_expires_at
                    and booking.reservation_expires_at <= timezone.now()
                ):
                    booking.status = Booking.Status.PAYMENT_UNCERTAIN
                    booking.save(update_fields=['status', 'updated_at'])
                    stats['uncertain'] += 1
                continue

            # Keep capacity protected while a Razorpay order still exists (orders stay payable upstream).
            now_inner = timezone.now()
            failed_item = next((item for item in gw_payments if item.get('status') == 'failed'), None)
            is_past_deadline = (
                booking.reservation_expires_at is None or booking.reservation_expires_at <= now_inner
            )
            if failed_item is not None:
                payment.status = Payment.Status.FAILED
                payment.razorpay_payment_id = failed_item.get('id') or payment.razorpay_payment_id
                payment.failure_reason = (
                    failed_item.get('error_description')
                    or failed_item.get('error_reason')
                    or 'Payment failed at gateway.'
                )
                payment.raw_payload = failed_item
                payment.save()

                has_other_live = (
                    Payment.objects.filter(booking=booking)
                    .exclude(pk=payment.pk)
                    .filter(status__in=[Payment.Status.CREATED, Payment.Status.AUTHORIZED, Payment.Status.CAPTURED])
                    .exists()
                )
                if (
                    not has_other_live
                    and payment.reservation_generation == booking.reservation_generation
                    and booking.status in {Booking.Status.PENDING_PAYMENT, Booking.Status.PAYMENT_UNCERTAIN}
                ):
                    if is_past_deadline:
                        booking.status = Booking.Status.PAYMENT_UNCERTAIN
                        booking.save(update_fields=['status', 'updated_at'])
                        stats['uncertain'] += 1
                    else:
                        booking.status = Booking.Status.PAYMENT_FAILED
                        booking.save(update_fields=['status', 'updated_at'])
            elif is_past_deadline and booking.status == Booking.Status.PENDING_PAYMENT:
                # Zero payment attempts recorded yet at gateway, but order_id remains payable: hold as PAYMENT_UNCERTAIN
                booking.status = Booking.Status.PAYMENT_UNCERTAIN
                booking.save(update_fields=['status', 'updated_at'])
                stats['uncertain'] += 1
                payment.save(update_fields=['updated_at'])
            else:
                # Advance updated_at on checked open Payment so FIFO reconciliation never starves >25 orders
                payment.save(update_fields=['updated_at'])

    # Also catch zero-order expired holds safely (only when ZERO Razorpay orders & ZERO attempts exist)
    now_after = timezone.now()
    with transaction.atomic():
        event = Event.objects.select_for_update().get(pk=booking_meta['event_id'])
        booking = Booking.objects.select_for_update().get(pk=booking_id)
        has_any_order = Payment.objects.filter(
            booking=booking,
            status__in=[Payment.Status.CREATED, Payment.Status.AUTHORIZED, Payment.Status.CAPTURED, Payment.Status.FAILED],
        ).exists()
        has_unresolved_attempt = PaymentOrderAttempt.objects.filter(
            booking=booking,
            status__in=[PaymentOrderAttempt.Status.IN_PROGRESS, PaymentOrderAttempt.Status.AMBIGUOUS],
        ).exists()
        if booking.status == Booking.Status.PENDING_PAYMENT and booking.reservation_expires_at and booking.reservation_expires_at <= now_after:
            if not has_any_order and not has_unresolved_attempt:
                booking.status = Booking.Status.EXPIRED
                booking.save(update_fields=['status', 'updated_at'])
                stats['expired'] += 1
            elif booking.status == Booking.Status.PENDING_PAYMENT:
                booking.status = Booking.Status.PAYMENT_UNCERTAIN
                booking.save(update_fields=['status', 'updated_at'])
                stats['uncertain'] += 1
        elif booking.status == Booking.Status.PAYMENT_UNCERTAIN:
            # Advance updated_at so FIFO ordering rotates fairly across uncertain holds
            booking.save(update_fields=['updated_at'])

    return stats


def reconcile_stale_holds_for_event(*, event_slug: str) -> None:
    """
    Resolve stale PENDING_PAYMENT holds (first) and rotate through PAYMENT_UNCERTAIN holds
    outside Event lock so active deadlines never starve behind >25 uncertain bookings.
    """
    now = timezone.now()
    unresolved_payment = Exists(
        Payment.objects.filter(
            booking_id=OuterRef('pk'),
            status__in=[Payment.Status.CREATED, Payment.Status.AUTHORIZED, Payment.Status.FAILED],
        )
    )
    unresolved_attempt = Exists(
        PaymentOrderAttempt.objects.filter(
            booking_id=OuterRef('pk'),
            status__in=[PaymentOrderAttempt.Status.IN_PROGRESS, PaymentOrderAttempt.Status.AMBIGUOUS],
        )
    )
    stale_pending_ids = list(
        Booking.objects.filter(
            event__slug=event_slug,
            status=Booking.Status.PENDING_PAYMENT,
            reservation_expires_at__lte=now,
        )
        .filter(unresolved_payment | unresolved_attempt)
        .order_by('reservation_expires_at', 'created_at', 'id')
        .values_list('id', flat=True)[:100]
    )
    uncertain_ids = list(
        Booking.objects.filter(
            event__slug=event_slug,
            status=Booking.Status.PAYMENT_UNCERTAIN,
        )
        .order_by('updated_at', 'id')
        .values_list('id', flat=True)[:25]
    )
    ordered_ids = list(dict.fromkeys([*stale_pending_ids, *uncertain_ids]))
    for bid in ordered_ids:
        reconcile_single_booking_outside_lock(booking_id=bid)


def create_order_for_booking(*, booking_id, user) -> dict[str, Any]:
    """
    Create or reuse a single authoritative Razorpay order for the booking leader.
    Prevents duplicate payable orders, enforces Option A registration closure, and recovers ambiguous attempts.
    """
    if not user or not user.is_authenticated:
        raise PermissionDenied('Authentication is required.')

    key_id, _ = get_razorpay_credentials()

    try:
        meta = Booking.objects.values('id', 'event_id', 'leader_id').get(pk=booking_id)
    except Booking.DoesNotExist as exc:
        raise ValidationError({'booking_id': 'Booking not found.'}) from exc

    if meta['leader_id'] != user.id:
        raise PermissionDenied('You do not own this booking.')

    # Always resolve any ambiguous order attempt or prior open order outside locks first
    reconcile_single_booking_outside_lock(booking_id=booking_id)
    now = timezone.now()

    attempt_id = None
    attempt_receipt = ''
    event_name = ''
    event_slug = ''
    booking_ref = ''
    amount_paise = 0
    currency = 'INR'
    reservation_expires_at = None
    prefill: dict[str, str] = {}

    with transaction.atomic():
        event = Event.objects.select_for_update().get(pk=meta['event_id'])
        booking = Booking.objects.select_for_update().get(pk=meta['id'])

        if booking.status == Booking.Status.CONFIRMED:
            raise BookingConflictError('This booking is already confirmed.')
        if booking.status == Booking.Status.MANUAL_REVIEW_REQUIRED:
            raise BookingConflictError(
                'This booking requires organizer manual review due to an exceptional payment state.'
            )
        if booking.status == Booking.Status.PAYMENT_UNCERTAIN:
            raise BookingConflictError(
                'A previous payment attempt is still processing or awaiting Razorpay confirmation. Please wait before retrying.'
            )
        if booking.amount_paise <= 0 and event.fee_paise <= 0:
            raise ValidationError({'booking_id': 'Free bookings do not require a payment order. Use free-confirm.'})

        has_active_reservation = (
            booking.status == Booking.Status.PENDING_PAYMENT
            and booking.reservation_expires_at is not None
            and booking.reservation_expires_at > now
        )
        if not has_active_reservation:
            # Option A: Expired/failed bookings MUST pass fresh open-registration & capacity checks
            assert_event_open_for_new_reservation(event, now)
            expire_conclusively_unpaid_holds_for_event(event, now)
            if event.capacity is not None:
                needed_units = _booking_demand_units(booking, event)
                occupied_by_others = count_occupied_capacity_units(
                    event,
                    now,
                    exclude_booking_id=booking.pk,
                )
                if occupied_by_others + needed_units > event.capacity:
                    if booking.status == Booking.Status.PENDING_PAYMENT:
                        booking.status = Booking.Status.EXPIRED
                        booking.save(update_fields=['status', 'updated_at'])
                    raise BookingConflictError(f'{event.official_name} has reached full capacity.')
            booking.amount_paise = event.fee_paise
            booking.currency = event.currency
            booking.status = Booking.Status.PENDING_PAYMENT
            booking.reservation_generation = (booking.reservation_generation or 1) + 1
            booking.reservation_expires_at = now + timedelta(seconds=RESERVATION_HOLD_SECONDS)
            booking.save(
                update_fields=[
                    'amount_paise',
                    'currency',
                    'status',
                    'reservation_generation',
                    'reservation_expires_at',
                    'updated_at',
                ]
            )

        if booking.amount_paise <= 0:
            raise ValidationError({'booking_id': 'Free bookings do not require a payment order. Use free-confirm.'})

        leader_member = booking.members.filter(is_leader=True).first()
        prefill = {
            'name': leader_member.full_name if leader_member else user.full_name,
            'email': leader_member.email if leader_member else user.email,
            'contact': leader_member.phone if leader_member else user.phone,
        }
        event_name = event.official_name
        event_slug = event.slug
        booking_ref = booking.booking_ref
        amount_paise = booking.amount_paise
        currency = booking.currency
        reservation_expires_at = booking.reservation_expires_at
        remaining_seconds = max(
            0, int((reservation_expires_at - now).total_seconds())
        ) if reservation_expires_at else 0

        if Payment.objects.filter(booking=booking, status=Payment.Status.CAPTURED).exists():
            raise BookingConflictError('Payment has already been captured for this booking.')

        if Payment.objects.filter(booking=booking, status=Payment.Status.AUTHORIZED).exists():
            booking.status = Booking.Status.PAYMENT_UNCERTAIN
            booking.save(update_fields=['status', 'updated_at'])
            raise BookingConflictError('An earlier payment is authorized and awaiting final gateway settlement.')

        # Reuse any open CREATED order matching current generation, amount, and currency
        booking_generation = booking.reservation_generation or 1
        existing_order = (
            Payment.objects.select_for_update()
            .filter(
                booking=booking,
                status=Payment.Status.CREATED,
                reservation_generation=booking_generation,
                amount_paise=booking.amount_paise,
                currency=booking.currency,
            )
            .order_by('-created_at')
            .first()
        )
        if existing_order is not None:
            return {
                'key_id': key_id,
                'razorpay_order_id': existing_order.razorpay_order_id,
                'amount_paise': amount_paise,
                'currency': currency,
                'booking_id': str(booking.id),
                'booking_ref': booking_ref,
                'event_name': event_name,
                'reservation_expires_at': reservation_expires_at,
                'remaining_seconds': remaining_seconds,
                'prefill': prefill,
            }

        # Expire stale IN_PROGRESS attempt from a crashed worker
        PaymentOrderAttempt.objects.filter(
            booking=booking,
            status=PaymentOrderAttempt.Status.IN_PROGRESS,
            expires_at__lte=now,
        ).update(
            status=PaymentOrderAttempt.Status.AMBIGUOUS,
            error_message='Order creation lease expired before completion.',
            updated_at=now,
        )

        # Keep receipt <= 40 chars so Razorpay GET /orders?receipt=... can recover it
        attempt_receipt = f'{booking_ref}:{uuid.uuid4().hex[:10]}'
        try:
            attempt = PaymentOrderAttempt.objects.create(
                booking=booking,
                idempotency_key=attempt_receipt,
                amount_paise=amount_paise,
                currency=currency,
                status=PaymentOrderAttempt.Status.IN_PROGRESS,
                reservation_generation=booking_generation,
                expires_at=now + timedelta(seconds=45),
            )
        except IntegrityError as exc:
            raise BookingConflictError(
                'A payment order creation request is already in progress for this booking. Please retry shortly.'
            ) from exc
        attempt_id = attempt.id

    # Phase B: Call Razorpay API strictly OUTSIDE any DB transaction or row lock
    try:
        gw_order = create_razorpay_order(
            amount_paise=amount_paise,
            currency=currency,
            receipt=attempt_receipt,
            notes={
                'booking_id': str(meta['id']),
                'booking_ref': booking_ref,
                'event_slug': event_slug,
                'attempt_key': attempt_receipt,
            },
        )
        order_id = gw_order.get('id') if isinstance(gw_order, dict) else None
        if not order_id:
            raise GatewayRequestError(
                'Razorpay did not return a valid order id.',
                is_ambiguous=True,
                classification='MISSING_ORDER_ID',
            )
    except Exception as exc:
        if isinstance(exc, GatewayRequestError):
            is_ambiguous = exc.is_ambiguous and not (
                exc.status_code is not None
                and 400 <= exc.status_code < 500
                and exc.status_code not in {408, 429}
            )
            error_classification = exc.classification or 'GATEWAY_ERROR'
            raised_exc = exc
        elif isinstance(
            exc,
            (
                TimeoutError,
                socket.timeout,
                http.client.HTTPException,
                json.JSONDecodeError,
                UnicodeDecodeError,
                OSError,
            ),
        ):
            is_ambiguous = True
            error_classification = f'TRANSPORT_{type(exc).__name__.upper()}'
            raised_exc = GatewayRequestError(
                f'Ambiguous Razorpay order creation failure: {type(exc).__name__}',
                is_ambiguous=True,
                classification=error_classification,
            )
        else:
            is_ambiguous = False
            error_classification = type(exc).__name__.upper()
            raised_exc = exc

        new_status = (
            PaymentOrderAttempt.Status.AMBIGUOUS
            if is_ambiguous
            else PaymentOrderAttempt.Status.FAILED
        )
        logger.warning(
            'Razorpay order creation did not succeed cleanly.',
            extra={
                'event': 'razorpay_order_attempt_error',
                'classification': error_classification,
                'is_ambiguous': is_ambiguous,
                'error_type': type(exc).__name__,
            },
        )
        with transaction.atomic():
            PaymentOrderAttempt.objects.filter(pk=attempt_id).update(
                status=new_status,
                last_error_classification=error_classification[:64],
                error_message=str(raised_exc)[:500],
                updated_at=timezone.now(),
            )
        raise raised_exc from exc

    # Phase C: Short atomic lock to persist Payment and complete PaymentOrderAttempt
    with transaction.atomic():
        Event.objects.select_for_update().get(pk=meta['event_id'])
        booking = Booking.objects.select_for_update().get(pk=meta['id'])
        attempt = PaymentOrderAttempt.objects.select_for_update().get(pk=attempt_id)

        if booking.status in {
            Booking.Status.CONFIRMED,
            Booking.Status.MANUAL_REVIEW_REQUIRED,
        }:
            attempt.status = PaymentOrderAttempt.Status.SUCCEEDED
            attempt.razorpay_order_id = order_id
            attempt.error_message = f'Booking transitioned to {booking.status} while order was created.'
            attempt.save(update_fields=['status', 'razorpay_order_id', 'error_message', 'updated_at'])
            raise BookingConflictError(f'Booking status changed to {booking.status} during order creation.')

        existing_order, _ = Payment.objects.get_or_create(
            razorpay_order_id=order_id,
            defaults={
                'booking': booking,
                'amount_paise': amount_paise,
                'currency': currency,
                'status': Payment.Status.CREATED,
                'reservation_generation': attempt.reservation_generation,
                'raw_payload': gw_order,
            },
        )
        attempt.status = PaymentOrderAttempt.Status.SUCCEEDED
        attempt.razorpay_order_id = order_id
        attempt.save(update_fields=['status', 'razorpay_order_id', 'updated_at'])

        now_c = timezone.now()
        rem_c = (
            max(0, int((booking.reservation_expires_at - now_c).total_seconds()))
            if booking.reservation_expires_at
            else 0
        )

        return {
            'key_id': key_id,
            'razorpay_order_id': existing_order.razorpay_order_id,
            'amount_paise': amount_paise,
            'currency': currency,
            'booking_id': str(booking.id),
            'booking_ref': booking_ref,
            'event_name': event_name,
            'reservation_expires_at': booking.reservation_expires_at,
            'remaining_seconds': rem_c,
            'prefill': prefill,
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
    """Confirm a zero-fee event booking server-side under Event -> Booking row locks (Option A enforced)."""
    if not user or not user.is_authenticated:
        raise PermissionDenied('Authentication is required.')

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

        if booking.amount_paise != 0 or event.fee_paise != 0:
            raise ValidationError({'booking_id': 'Paid bookings require Razorpay payment verification.'})

        has_active_reservation = (
            booking.status == Booking.Status.PENDING_PAYMENT
            and booking.reservation_expires_at is not None
            and booking.reservation_expires_at > now
        )
        if not has_active_reservation:
            assert_event_open_for_new_reservation(event, now)
            expire_conclusively_unpaid_holds_for_event(event, now)
            if booking.status in {Booking.Status.EXPIRED, Booking.Status.PAYMENT_FAILED}:
                raise BookingConflictError(
                    'Reservation expired. Please resume registration to verify seat availability first.'
                )

        confirmed_booking, _ = _confirm_locked_booking(
            event=event,
            booking=booking,
            payment=None,
            actor=user,
            source='free_confirm',
        )
        if confirmed_booking.status != Booking.Status.CONFIRMED:
            raise BookingConflictError(
                f'{event.official_name} booking could not be confirmed (status: {confirmed_booking.status}).'
            )
        return confirmed_booking


def _safe_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _extract_safe_gateway_metadata(
    *,
    event_type: str,
    payment_entity: dict[str, Any],
    order_entity: dict[str, Any],
    refund_entity: dict[str, Any],
    dispute_entity: dict[str, Any],
    booking: Booking | None = None,
    payment: Payment | None = None,
    note_mismatch: bool = False,
) -> dict[str, Any]:
    """Extract strictly non-PII, secret-free diagnostic metadata from a verified webhook payload."""
    meta: dict[str, Any] = {'event_type': event_type}
    if refund_entity:
        for key in ('id', 'status', 'speed_processed', 'speed_requested', 'batch_id'):
            if refund_entity.get(key) is not None:
                meta[f'refund_{key}'] = str(refund_entity[key])[:80]
    if dispute_entity:
        for key in ('id', 'status', 'phase', 'reason_code', 'respond_by'):
            if dispute_entity.get(key) is not None:
                meta[f'dispute_{key}'] = str(dispute_entity[key])[:80]
        if dispute_entity.get('amount_deducted') is not None:
            meta['amount_deducted'] = dispute_entity.get('amount_deducted')
    if payment_entity:
        for key in ('status', 'method', 'error_reason', 'error_code'):
            if payment_entity.get(key) is not None:
                meta[f'payment_{key}'] = str(payment_entity[key])[:80]
    if order_entity and order_entity.get('status') is not None:
        meta['order_status'] = str(order_entity['status'])[:40]
    if booking is not None:
        meta['booking_ref'] = booking.booking_ref
        meta['booking_status_snapshot'] = booking.status
    if payment is not None:
        meta['payment_status_snapshot'] = payment.status
    if note_mismatch:
        meta['note_mismatch'] = True
    return meta


def _record_webhook_financial_event(
    *,
    webhook_record: WebhookEvent,
    event_id: str,
    event_type: str,
    gateway_entity_id: str,
    order_id: str,
    razorpay_payment_id: str,
    amount_paise: int | None,
    currency: str,
    payment: Payment | None,
    booking: Booking | None,
    resolution_status: str,
    summary: str,
    raw_metadata: dict[str, Any],
) -> FinancialEvent:
    """
    Persist an auditable FinancialEvent + AuditLog inside the active webhook transaction.
    Never modifies Payment.status='CAPTURED' or Booking.status='CONFIRMED' and never initiates refunds.
    """
    fin_event, created = FinancialEvent.objects.get_or_create(
        external_event_id=event_id,
        defaults={
            'webhook_event': webhook_record,
            'payment': payment,
            'booking': booking,
            'provider': webhook_record.provider,
            'event_type': event_type,
            'gateway_entity_id': gateway_entity_id[:64],
            'razorpay_order_id': order_id[:64],
            'razorpay_payment_id': razorpay_payment_id[:64],
            'amount_paise': amount_paise,
            'currency': currency[:8],
            'resolution_status': resolution_status,
            'payment_status_snapshot': payment.status if payment is not None else '',
            'summary': summary,
            'raw_metadata': raw_metadata,
        },
    )
    if created:
        if event_type.startswith('refund.'):
            audit_action = (
                'GATEWAY_REFUND_EVENT'
                if resolution_status == FinancialEvent.ResolutionStatus.LINKED
                else 'GATEWAY_REFUND_EVENT_UNRESOLVED'
            )
        elif event_type.startswith('payment.dispute.'):
            audit_action = (
                'GATEWAY_DISPUTE_EVENT'
                if resolution_status == FinancialEvent.ResolutionStatus.LINKED
                else 'GATEWAY_DISPUTE_EVENT_UNRESOLVED'
            )
        elif resolution_status == FinancialEvent.ResolutionStatus.UNRESOLVED:
            audit_action = 'GATEWAY_FINANCIAL_EVENT_UNRESOLVED'
        else:
            audit_action = 'GATEWAY_LIFECYCLE_EVENT'

        log_audit_event(
            actor=None,
            action=audit_action,
            target_type='Booking' if booking is not None else 'WebhookEvent',
            target_id=str(booking.id) if booking is not None else event_id,
            reason=summary[:255],
            metadata={
                'external_event_id': event_id,
                'event_type': event_type,
                'resolution_status': resolution_status,
                'gateway_entity_id': gateway_entity_id[:64],
                'razorpay_order_id': order_id[:64],
                'razorpay_payment_id': razorpay_payment_id[:64],
                'amount_paise': amount_paise,
                'currency': currency[:8],
                'booking_ref': booking.booking_ref if booking is not None else '',
                'payment_status_snapshot': payment.status if payment is not None else '',
            },
        )
    return fin_event


def handle_razorpay_webhook(
    *,
    raw_body: bytes,
    signature: str,
    header_event_id: str | None = None,
) -> dict[str, Any]:
    """
    Verify Razorpay webhook signature and persist payment/booking/outbox/financial-event state
    atomically without ever blocking on external email delivery.
    """
    if not verify_webhook_signature(raw_body=raw_body, signature=signature):
        raise PaymentVerificationError('Invalid webhook signature.')

    try:
        payload = json.loads(raw_body.decode('utf-8'))
    except Exception as exc:
        raise ValidationError({'payload': 'Invalid JSON webhook body.'}) from exc

    if not isinstance(payload, dict):
        raise ValidationError({'payload': 'Webhook payload must be a JSON object.'})

    event_type = (payload.get('event') or 'unknown').strip()
    event_id = (header_event_id or '').strip() or hashlib.sha256(raw_body).hexdigest()

    payload_section = _safe_dict(payload.get('payload'))
    payment_entity = _safe_dict(_safe_dict(payload_section.get('payment')).get('entity'))
    order_entity = _safe_dict(_safe_dict(payload_section.get('order')).get('entity'))
    refund_entity = _safe_dict(_safe_dict(payload_section.get('refund')).get('entity'))
    dispute_entity = _safe_dict(_safe_dict(payload_section.get('dispute')).get('entity'))

    payment_order_id = str(payment_entity.get('order_id') or '').strip()
    entity_order_id = str(order_entity.get('id') or '').strip()
    order_id = payment_order_id or entity_order_id
    razorpay_payment_id = str(
        payment_entity.get('id')
        or refund_entity.get('payment_id')
        or dispute_entity.get('payment_id')
        or ''
    ).strip()
    gateway_entity_id = str(
        refund_entity.get('id')
        or dispute_entity.get('id')
        or razorpay_payment_id
        or order_id
        or event_id
    ).strip()

    notes: dict[str, Any] = {}
    for ent in (order_entity, payment_entity, refund_entity, dispute_entity):
        if isinstance(ent.get('notes'), dict):
            notes.update(ent['notes'])
    receipt = str(
        order_entity.get('receipt')
        or refund_entity.get('receipt')
        or notes.get('attempt_key')
        or ''
    ).strip()

    raw_amount = (
        refund_entity.get('amount')
        if refund_entity.get('amount') is not None
        else dispute_entity.get('amount')
        if dispute_entity.get('amount') is not None
        else payment_entity.get('amount')
        if payment_entity.get('amount') is not None
        else order_entity.get('amount_paid')
        if order_entity.get('amount_paid') is not None
        else order_entity.get('amount')
    )
    try:
        if raw_amount is not None and not isinstance(raw_amount, bool) and int(raw_amount) >= 0:
            event_amount_paise = int(raw_amount)
        else:
            event_amount_paise = None
    except (TypeError, ValueError):
        event_amount_paise = None
    event_currency = str(
        refund_entity.get('currency')
        or dispute_entity.get('currency')
        or payment_entity.get('currency')
        or order_entity.get('currency')
        or ''
    ).strip()[:8]

    core_payment_events = {'payment.captured', 'order.paid', 'payment.authorized', 'payment.failed'}
    is_financial_lifecycle_event = (
        event_type not in core_payment_events
        or event_type.startswith('refund.')
        or event_type.startswith('payment.dispute.')
    )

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

        if is_financial_lifecycle_event:
            by_order = (
                Payment.objects.select_related('booking')
                .filter(razorpay_order_id=order_id)
                .first()
                if order_id
                else None
            )
            by_payment = (
                Payment.objects.select_related('booking')
                .filter(razorpay_payment_id=razorpay_payment_id)
                .first()
                if razorpay_payment_id
                else None
            )

            link_conflict = False
            candidate_payment: Payment | None = None
            if by_order is not None and by_payment is not None and by_order.pk != by_payment.pk:
                link_conflict = True
            elif by_order is not None and razorpay_payment_id and by_order.razorpay_payment_id and by_order.razorpay_payment_id != razorpay_payment_id:
                link_conflict = True
            else:
                candidate_payment = by_payment or by_order

            locked_payment: Payment | None = None
            locked_booking: Booking | None = None
            note_mismatch = False
            if candidate_payment is not None and not link_conflict:
                Event.objects.select_for_update().get(pk=candidate_payment.booking.event_id)
                locked_booking = Booking.objects.select_for_update().get(pk=candidate_payment.booking_id)
                locked_payment = Payment.objects.select_for_update().get(pk=candidate_payment.pk)
                note_booking_id = str(notes.get('booking_id') or '').strip()
                note_booking_ref = str(notes.get('booking_ref') or '').strip()
                if (note_booking_id and note_booking_id != str(locked_booking.id)) or (
                    note_booking_ref and note_booking_ref != locked_booking.booking_ref
                ):
                    note_mismatch = True
                    locked_payment = None
                    locked_booking = None

            resolution = (
                FinancialEvent.ResolutionStatus.LINKED
                if locked_payment is not None and locked_booking is not None
                else FinancialEvent.ResolutionStatus.UNRESOLVED
            )
            if resolution == FinancialEvent.ResolutionStatus.LINKED and locked_booking is not None and locked_payment is not None:
                summary = (
                    f'Gateway event {event_type} ({gateway_entity_id}) recorded for booking '
                    f'{locked_booking.booking_ref}; payment status ({locked_payment.status}) preserved.'
                )
            elif link_conflict or note_mismatch:
                summary = (
                    f'Conflicting payment/booking references on gateway event {event_type} ({gateway_entity_id}); '
                    f'recorded unresolved without mutating local payment state.'
                )
            else:
                summary = (
                    f'Unresolved gateway event {event_type} ({gateway_entity_id}) could not be reliably matched '
                    f'to a local payment/booking.'
                )

            _record_webhook_financial_event(
                webhook_record=webhook_record,
                event_id=event_id,
                event_type=event_type,
                gateway_entity_id=gateway_entity_id,
                order_id=order_id,
                razorpay_payment_id=razorpay_payment_id,
                amount_paise=event_amount_paise,
                currency=event_currency,
                payment=locked_payment,
                booking=locked_booking,
                resolution_status=resolution,
                summary=summary,
                raw_metadata=_extract_safe_gateway_metadata(
                    event_type=event_type,
                    payment_entity=payment_entity,
                    order_entity=order_entity,
                    refund_entity=refund_entity,
                    dispute_entity=dispute_entity,
                    booking=locked_booking,
                    payment=locked_payment,
                    note_mismatch=note_mismatch or link_conflict,
                ),
            )
            webhook_record.processed = True
            webhook_record.processed_at = timezone.now()
            webhook_record.processing_error = '' if resolution == FinancialEvent.ResolutionStatus.LINKED else summary[:250]
            webhook_record.save(update_fields=['processed', 'processed_at', 'processing_error'])
            return {
                'status': 'processed',
                'event_id': event_id,
                'event_type': event_type,
                'resolution_status': resolution,
            }

        if not order_id:
            summary = f'Core payment webhook {event_type} missing razorpay order_id.'
            _record_webhook_financial_event(
                webhook_record=webhook_record,
                event_id=event_id,
                event_type=event_type,
                gateway_entity_id=gateway_entity_id,
                order_id='',
                razorpay_payment_id=razorpay_payment_id,
                amount_paise=event_amount_paise,
                currency=event_currency,
                payment=None,
                booking=None,
                resolution_status=FinancialEvent.ResolutionStatus.UNRESOLVED,
                summary=summary,
                raw_metadata=_extract_safe_gateway_metadata(
                    event_type=event_type,
                    payment_entity=payment_entity,
                    order_entity=order_entity,
                    refund_entity=refund_entity,
                    dispute_entity=dispute_entity,
                ),
            )
            webhook_record.processed = True
            webhook_record.processed_at = timezone.now()
            webhook_record.processing_error = 'No razorpay order_id present in payload.'
            webhook_record.save(update_fields=['processed', 'processed_at', 'processing_error'])
            return {'status': 'ignored', 'event_id': event_id, 'event_type': event_type}

        meta = (
            Payment.objects.select_related('booking')
            .values('id', 'booking_id', 'booking__event_id')
            .filter(razorpay_order_id=order_id)
            .first()
        )

        # Recover orphaned Phase B orders if receipt / attempt linkage exists on webhook payload
        if meta is None and (receipt or notes.get('booking_id')):
            attempt_match = (
                PaymentOrderAttempt.objects.select_related('booking')
                .filter(idempotency_key=receipt)
                .first()
                if receipt
                else None
            )
            if attempt_match is None and notes.get('booking_id'):
                attempt_match = (
                    PaymentOrderAttempt.objects.select_related('booking')
                    .filter(
                        booking_id=notes.get('booking_id'),
                        status__in=[PaymentOrderAttempt.Status.IN_PROGRESS, PaymentOrderAttempt.Status.AMBIGUOUS],
                    )
                    .order_by('-created_at')
                    .first()
                )
            if attempt_match is not None:
                event = Event.objects.select_for_update().get(pk=attempt_match.booking.event_id)
                booking = Booking.objects.select_for_update().get(pk=attempt_match.booking_id)
                attempt_locked = PaymentOrderAttempt.objects.select_for_update().get(pk=attempt_match.pk)
                recovered_payment, _ = Payment.objects.get_or_create(
                    razorpay_order_id=order_id,
                    defaults={
                        'booking': booking,
                        'amount_paise': attempt_locked.amount_paise,
                        'currency': attempt_locked.currency,
                        'status': Payment.Status.CREATED,
                        'reservation_generation': attempt_locked.reservation_generation,
                        'raw_payload': payload,
                    },
                )
                attempt_locked.status = PaymentOrderAttempt.Status.SUCCEEDED
                attempt_locked.razorpay_order_id = order_id
                attempt_locked.save(update_fields=['status', 'razorpay_order_id', 'updated_at'])
                meta = {
                    'id': recovered_payment.id,
                    'booking_id': booking.id,
                    'booking__event_id': event.id,
                }

        if meta is None:
            summary = f'Order {order_id} for {event_type} not found locally.'
            _record_webhook_financial_event(
                webhook_record=webhook_record,
                event_id=event_id,
                event_type=event_type,
                gateway_entity_id=gateway_entity_id,
                order_id=order_id,
                razorpay_payment_id=razorpay_payment_id,
                amount_paise=event_amount_paise,
                currency=event_currency,
                payment=None,
                booking=None,
                resolution_status=FinancialEvent.ResolutionStatus.UNRESOLVED,
                summary=summary,
                raw_metadata=_extract_safe_gateway_metadata(
                    event_type=event_type,
                    payment_entity=payment_entity,
                    order_entity=order_entity,
                    refund_entity=refund_entity,
                    dispute_entity=dispute_entity,
                ),
            )
            webhook_record.processed = True
            webhook_record.processed_at = timezone.now()
            webhook_record.processing_error = f'Order {order_id} not found locally.'
            webhook_record.save(update_fields=['processed', 'processed_at', 'processing_error'])
            return {'status': 'ignored', 'event_id': event_id, 'event_type': event_type}

        event = Event.objects.select_for_update().get(pk=meta['booking__event_id'])
        booking = Booking.objects.select_for_update().get(pk=meta['booking_id'])
        payment = Payment.objects.select_for_update().get(pk=meta['id'])

        if payment_order_id and entity_order_id and payment_order_id != entity_order_id:
            summary = 'Mismatched payment.order_id and order.id in payload.'
            _record_webhook_financial_event(
                webhook_record=webhook_record,
                event_id=event_id,
                event_type=event_type,
                gateway_entity_id=gateway_entity_id,
                order_id=order_id,
                razorpay_payment_id=razorpay_payment_id,
                amount_paise=event_amount_paise,
                currency=event_currency,
                payment=payment,
                booking=booking,
                resolution_status=FinancialEvent.ResolutionStatus.UNRESOLVED,
                summary=summary,
                raw_metadata=_extract_safe_gateway_metadata(
                    event_type=event_type,
                    payment_entity=payment_entity,
                    order_entity=order_entity,
                    refund_entity=refund_entity,
                    dispute_entity=dispute_entity,
                    booking=booking,
                    payment=payment,
                    note_mismatch=True,
                ),
            )
            webhook_record.processed = True
            webhook_record.processed_at = timezone.now()
            webhook_record.processing_error = summary
            webhook_record.save(update_fields=['processed', 'processed_at', 'processing_error'])
            return {'status': 'rejected_mismatch', 'event_id': event_id}

        note_booking_id = str(notes.get('booking_id') or '').strip()
        note_booking_ref = str(notes.get('booking_ref') or '').strip()
        if (note_booking_id and note_booking_id != str(booking.id)) or (
            note_booking_ref and note_booking_ref != booking.booking_ref
        ):
            summary = 'Booking association mismatch in webhook notes.'
            _record_webhook_financial_event(
                webhook_record=webhook_record,
                event_id=event_id,
                event_type=event_type,
                gateway_entity_id=gateway_entity_id,
                order_id=order_id,
                razorpay_payment_id=razorpay_payment_id,
                amount_paise=event_amount_paise,
                currency=event_currency,
                payment=payment,
                booking=booking,
                resolution_status=FinancialEvent.ResolutionStatus.UNRESOLVED,
                summary=summary,
                raw_metadata=_extract_safe_gateway_metadata(
                    event_type=event_type,
                    payment_entity=payment_entity,
                    order_entity=order_entity,
                    refund_entity=refund_entity,
                    dispute_entity=dispute_entity,
                    booking=booking,
                    payment=payment,
                    note_mismatch=True,
                ),
            )
            webhook_record.processed = True
            webhook_record.processed_at = timezone.now()
            webhook_record.processing_error = summary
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
                summary = f'Amount mismatch: expected {payment.amount_paise}, got {paid_amount}.'
                _record_webhook_financial_event(
                    webhook_record=webhook_record,
                    event_id=event_id,
                    event_type=event_type,
                    gateway_entity_id=gateway_entity_id,
                    order_id=order_id,
                    razorpay_payment_id=razorpay_payment_id,
                    amount_paise=event_amount_paise,
                    currency=event_currency,
                    payment=payment,
                    booking=booking,
                    resolution_status=FinancialEvent.ResolutionStatus.UNRESOLVED,
                    summary=summary,
                    raw_metadata=_extract_safe_gateway_metadata(
                        event_type=event_type,
                        payment_entity=payment_entity,
                        order_entity=order_entity,
                        refund_entity=refund_entity,
                        dispute_entity=dispute_entity,
                        booking=booking,
                        payment=payment,
                        note_mismatch=True,
                    ),
                )
                webhook_record.processed = True
                webhook_record.processed_at = timezone.now()
                webhook_record.processing_error = summary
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
                summary = f'Currency mismatch: expected {payment.currency}, got {paid_currency}.'
                _record_webhook_financial_event(
                    webhook_record=webhook_record,
                    event_id=event_id,
                    event_type=event_type,
                    gateway_entity_id=gateway_entity_id,
                    order_id=order_id,
                    razorpay_payment_id=razorpay_payment_id,
                    amount_paise=event_amount_paise,
                    currency=event_currency,
                    payment=payment,
                    booking=booking,
                    resolution_status=FinancialEvent.ResolutionStatus.UNRESOLVED,
                    summary=summary,
                    raw_metadata=_extract_safe_gateway_metadata(
                        event_type=event_type,
                        payment_entity=payment_entity,
                        order_entity=order_entity,
                        refund_entity=refund_entity,
                        dispute_entity=dispute_entity,
                        booking=booking,
                        payment=payment,
                        note_mismatch=True,
                    ),
                )
                webhook_record.processed = True
                webhook_record.processed_at = timezone.now()
                webhook_record.processing_error = summary
                webhook_record.save(update_fields=['processed', 'processed_at', 'processing_error'])
                log_audit_event(
                    actor=None,
                    action='WEBHOOK_CURRENCY_MISMATCH',
                    target_type='Payment',
                    target_id=str(payment.id),
                    reason=webhook_record.processing_error,
                    metadata={'event_id': event_id, 'order_id': order_id},
                )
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
                dispatch_email_after_commit=False,
            )
        elif event_type == 'payment.authorized':
            if payment.status not in {Payment.Status.CAPTURED, Payment.Status.MANUAL_REVIEW}:
                payment.status = Payment.Status.AUTHORIZED
                payment.razorpay_payment_id = razorpay_payment_id or payment.razorpay_payment_id
                payment.method = payment_entity.get('method', '') or payment.method
                payment.raw_payload = payload
                payment.save(update_fields=['status', 'razorpay_payment_id', 'method', 'raw_payload', 'updated_at'])
                if (
                    payment.reservation_generation == booking.reservation_generation
                    and booking.status == Booking.Status.PENDING_PAYMENT
                    and booking.reservation_expires_at
                    and booking.reservation_expires_at <= timezone.now()
                ):
                    booking.status = Booking.Status.PAYMENT_UNCERTAIN
                    booking.save(update_fields=['status', 'updated_at'])
        elif event_type == 'payment.failed':
            if payment.status not in {Payment.Status.CAPTURED, Payment.Status.MANUAL_REVIEW}:
                payment.status = Payment.Status.FAILED
                payment.razorpay_payment_id = razorpay_payment_id or payment.razorpay_payment_id
                payment.failure_reason = (
                    payment_entity.get('error_description')
                    or payment_entity.get('error_reason')
                    or 'Payment failed at gateway.'
                )
                payment.raw_payload = payload
                payment.save()
                # Do NOT downgrade booking if another active/captured Payment exists or generation superseded!
                has_other_live = (
                    Payment.objects.filter(booking=booking)
                    .exclude(pk=payment.pk)
                    .filter(
                        status__in=[
                            Payment.Status.CREATED,
                            Payment.Status.AUTHORIZED,
                            Payment.Status.CAPTURED,
                        ]
                    )
                    .exists()
                )
                if (
                    payment.reservation_generation == booking.reservation_generation
                    and booking.status in {Booking.Status.PENDING_PAYMENT, Booking.Status.PAYMENT_UNCERTAIN}
                    and not has_other_live
                ):
                    now_fail = timezone.now()
                    is_expired = booking.reservation_expires_at and booking.reservation_expires_at <= now_fail
                    # Hold capacity as PAYMENT_UNCERTAIN past deadline since Razorpay order stays payable
                    booking.status = (
                        Booking.Status.PAYMENT_UNCERTAIN if is_expired else Booking.Status.PAYMENT_FAILED
                    )
                    booking.save(update_fields=['status', 'updated_at'])

        webhook_record.processed = True
        webhook_record.processed_at = timezone.now()
        webhook_record.save(update_fields=['processed', 'processed_at'])

        return {'status': 'processed', 'event_id': event_id, 'event_type': event_type}


def _safe_reconcile_worker_id() -> str:
    return socket.gethostname()[:48] or 'worker'


def _safe_record_skipped_overlap_run(*, trigger: str, older_than_minutes: int, max_bookings: int, worker_id: str) -> None:
    try:
        ReconciliationRun.objects.create(
            trigger=trigger,
            status=ReconciliationRun.Status.SKIPPED_OVERLAP,
            worker_id=worker_id[:64],
            older_than_minutes=max(0, int(older_than_minutes)),
            max_bookings=max(1, int(max_bookings)),
            completed_at=timezone.now(),
        )
    except Exception as exc:
        logger.warning(
            'Could not persist skipped reconciliation telemetry.',
            extra={'event': 'reconcile_telemetry_error', 'error_type': type(exc).__name__},
        )


def _safe_start_reconcile_run(*, trigger: str, older_than_minutes: int, max_bookings: int, worker_id: str) -> ReconciliationRun | None:
    try:
        now = timezone.now()
        # Any RUNNING row while we hold the exclusive session advisory lock came from an interrupted worker
        ReconciliationRun.objects.filter(status=ReconciliationRun.Status.RUNNING).update(
            status=ReconciliationRun.Status.FAILED,
            completed_at=now,
            error_classifications=['WORKER_INTERRUPTED'],
            last_error='Previous reconciliation worker exited before completing telemetry.',
        )
        return ReconciliationRun.objects.create(
            trigger=trigger,
            status=ReconciliationRun.Status.RUNNING,
            worker_id=worker_id[:64],
            older_than_minutes=max(0, int(older_than_minutes)),
            max_bookings=max(1, int(max_bookings)),
        )
    except Exception as exc:
        logger.warning(
            'Could not persist start of reconciliation run.',
            extra={'event': 'reconcile_telemetry_error', 'error_type': type(exc).__name__},
        )
        return None


def _safe_finish_reconcile_run(
    run_record: ReconciliationRun | None,
    *,
    stats: dict[str, int | bool],
    error_classifications: list[str],
    last_error: str = '',
    unhandled: bool = False,
) -> None:
    if run_record is None:
        return
    try:
        if unhandled or int(stats.get('errors', 0)) > 0:
            final_status = ReconciliationRun.Status.FAILED
        elif stats.get('stopped_early'):
            final_status = ReconciliationRun.Status.STOPPED_EARLY
        else:
            final_status = ReconciliationRun.Status.SUCCEEDED

        unique_classes = sorted({str(c)[:64] for c in error_classifications if c})[:20]
        clean_err = sanitize_log_text(last_error)[:500]
        ReconciliationRun.objects.filter(pk=run_record.pk).update(
            status=final_status,
            completed_at=timezone.now(),
            checked_count=int(stats.get('checked', 0)),
            confirmed_count=int(stats.get('confirmed', 0)),
            manual_review_count=int(stats.get('manual_review', 0)),
            uncertain_count=int(stats.get('uncertain', 0)),
            expired_count=int(stats.get('expired', 0)),
            recovered_orders_count=int(stats.get('recovered_orders', 0)),
            error_count=int(stats.get('errors', 0)),
            error_classifications=unique_classes,
            last_error=clean_err,
        )
    except Exception as exc:
        logger.warning(
            'Could not persist completion telemetry for reconciliation run.',
            extra={'event': 'reconcile_telemetry_error', 'error_type': type(exc).__name__},
        )


def reconcile_pending_payments(
    *,
    older_than_minutes: int = 0,
    max_bookings: int = 50,
    deadline_seconds: float | None = None,
    trigger: str = ReconciliationRun.Trigger.SYSTEM,
) -> dict[str, int | bool]:
    """
    Safely reconcile unresolved orders, ambiguous order attempts, and stale reservations using a
    PostgreSQL session advisory lock (released unconditionally in finally) and bounded deadline.
    Persists isolated ReconciliationRun telemetry that never rolls back payment confirmations.
    Never initiates refunds.
    """
    conn = connections['default']
    lock_acquired = False
    worker_id = _safe_reconcile_worker_id()
    if conn.vendor == 'postgresql':
        conn.ensure_connection()
        with conn.cursor() as cursor:
            cursor.execute('SELECT pg_try_advisory_lock(%s);', [PAYMENT_RECONCILE_ADVISORY_LOCK_KEY])
            row = cursor.fetchone()
            lock_acquired = bool(row and row[0])
        if not lock_acquired:
            _safe_record_skipped_overlap_run(
                trigger=trigger,
                older_than_minutes=older_than_minutes,
                max_bookings=max_bookings,
                worker_id=worker_id,
            )
            return {
                'checked': 0,
                'confirmed': 0,
                'manual_review': 0,
                'uncertain': 0,
                'expired': 0,
                'recovered_orders': 0,
                'errors': 0,
                'skipped_overlap': True,
                'stopped_early': False,
            }

    stats: dict[str, int | bool] = {
        'checked': 0,
        'confirmed': 0,
        'manual_review': 0,
        'uncertain': 0,
        'expired': 0,
        'recovered_orders': 0,
        'errors': 0,
        'skipped_overlap': False,
        'stopped_early': False,
    }
    deadline = (
        time.monotonic() + float(deadline_seconds)
        if deadline_seconds is not None and float(deadline_seconds) > 0
        else None
    )
    run_record = _safe_start_reconcile_run(
        trigger=trigger,
        older_than_minutes=older_than_minutes,
        max_bookings=max_bookings,
        worker_id=worker_id,
    )
    collected_error_classes: list[str] = []
    last_error_msg = ''
    unhandled_exc = False

    try:
        now = timezone.now()
        cutoff = now - timedelta(minutes=max(0, older_than_minutes))

        payment_booking_ids = list(
            Payment.objects.filter(
                status__in=[Payment.Status.CREATED, Payment.Status.AUTHORIZED],
                created_at__lte=cutoff,
            )
            .order_by('updated_at', 'booking_id')
            .values_list('booking_id', flat=True)
        )
        attempt_booking_ids = list(
            PaymentOrderAttempt.objects.filter(
                Q(status=PaymentOrderAttempt.Status.AMBIGUOUS)
                | Q(status=PaymentOrderAttempt.Status.IN_PROGRESS, expires_at__lte=now),
            )
            .order_by('created_at', 'booking_id')
            .values_list('booking_id', flat=True)
        )
        stale_hold_booking_ids = list(
            Booking.objects.filter(
                status=Booking.Status.PENDING_PAYMENT,
                reservation_expires_at__lte=now,
            )
            .order_by('reservation_expires_at', 'created_at', 'id')
            .values_list('id', flat=True)
        )
        uncertain_booking_ids = list(
            Booking.objects.filter(
                status=Booking.Status.PAYMENT_UNCERTAIN,
            )
            .order_by('updated_at', 'id')
            .values_list('id', flat=True)
        )

        # Deterministic FIFO prioritization: active attempts/holds first, then oldest-updated uncertain holds
        target_ids = list(
            dict.fromkeys([
                *attempt_booking_ids,
                *stale_hold_booking_ids,
                *payment_booking_ids,
                *uncertain_booking_ids,
            ])
        )[:max_bookings]

        for bid in target_ids:
            if deadline is not None and time.monotonic() >= deadline:
                stats['stopped_early'] = True
                break
            stats['checked'] += 1
            res = reconcile_single_booking_outside_lock(booking_id=bid)
            for k in ('confirmed', 'manual_review', 'uncertain', 'expired', 'recovered_orders', 'errors'):
                stats[k] += int(res.get(k, 0))
            if res.get('error_classifications'):
                collected_error_classes.extend(res['error_classifications'])

        if int(stats['errors']) > 0 and not last_error_msg:
            last_error_msg = f"Completed with {stats['errors']} gateway/booking reconciliation error(s)."

        return stats
    except Exception as exc:
        unhandled_exc = True
        stats['errors'] = int(stats.get('errors', 0)) + 1
        err_cls = exc.classification if isinstance(exc, GatewayRequestError) else type(exc).__name__.upper()
        collected_error_classes.append(err_cls[:64])
        last_error_msg = f'Unhandled reconciliation failure: {type(exc).__name__}'
        raise
    finally:
        _safe_finish_reconcile_run(
            run_record,
            stats=stats,
            error_classifications=collected_error_classes,
            last_error=last_error_msg,
            unhandled=unhandled_exc,
        )
        if lock_acquired and conn.vendor == 'postgresql':
            try:
                if conn.needs_rollback:
                    conn.rollback()
                with conn.cursor() as cursor:
                    cursor.execute('SELECT pg_advisory_unlock(%s);', [PAYMENT_RECONCILE_ADVISORY_LOCK_KEY])
            except Exception:
                try:
                    conn.close()
                except Exception:
                    pass


def get_finance_summary(*, scoped_event_ids: list[int] | None = None) -> dict[str, Any]:
    now = timezone.now()
    booking_qs = Booking.objects.all()
    event_qs = Event.objects.all()
    if scoped_event_ids is not None:
        booking_qs = booking_qs.filter(event_id__in=scoped_event_ids)
        event_qs = event_qs.filter(id__in=scoped_event_ids)

    totals = booking_qs.aggregate(
        total_revenue_paise=Sum('amount_paise', filter=Q(status=Booking.Status.CONFIRMED)),
        manual_review_paise=Sum('amount_paise', filter=Q(status=Booking.Status.MANUAL_REVIEW_REQUIRED)),
        confirmed_count=Count('id', filter=Q(status=Booking.Status.CONFIRMED)),
        pending_count=Count(
            'id',
            filter=Q(status=Booking.Status.PENDING_PAYMENT, reservation_expires_at__gt=now),
        ),
        uncertain_count=Count('id', filter=Q(status=Booking.Status.PAYMENT_UNCERTAIN)),
        manual_review_count=Count('id', filter=Q(status=Booking.Status.MANUAL_REVIEW_REQUIRED)),
    )

    events = (
        event_qs.annotate(
            confirmed_count=Count('bookings', filter=Q(bookings__status=Booking.Status.CONFIRMED)),
            revenue_paise=Sum(
                'bookings__amount_paise',
                filter=Q(bookings__status=Booking.Status.CONFIRMED),
            ),
            manual_review_count=Count(
                'bookings',
                filter=Q(bookings__status=Booking.Status.MANUAL_REVIEW_REQUIRED),
            ),
            uncertain_count=Count(
                'bookings',
                filter=Q(bookings__status=Booking.Status.PAYMENT_UNCERTAIN),
            ),
        )
        .order_by('display_order', 'id')
    )

    return {
        'total_revenue_paise': totals['total_revenue_paise'] or 0,
        'total_revenue_rupees': (totals['total_revenue_paise'] or 0) // 100,
        'manual_review_paise': totals['manual_review_paise'] or 0,
        'confirmed_count': totals['confirmed_count'] or 0,
        'pending_count': totals['pending_count'] or 0,
        'uncertain_count': totals['uncertain_count'] or 0,
        'manual_review_count': totals['manual_review_count'] or 0,
        'events': [
            {
                'slug': ev.slug,
                'official_name': ev.official_name,
                'registration_mode': ev.registration_mode,
                'capacity': ev.capacity,
                'capacity_unit': ev.capacity_unit,
                'fee_rupees': ev.fee_rupees,
                'confirmed_count': ev.confirmed_count,
                'revenue_rupees': (ev.revenue_paise or 0) // 100,
                'manual_review_count': ev.manual_review_count,
                'uncertain_count': ev.uncertain_count,
            }
            for ev in events
        ],
    }


def sync_booking_payment_status(*, booking_id, user) -> dict[str, Any]:
    """
    Participant-safe self-reconciliation endpoint service.
    Uses existing reconcile_single_booking_outside_lock + Event->Booking->Payment locks,
    never accepts client-supplied amounts/statuses, and never creates a new Razorpay order.
    """
    if not user or not user.is_authenticated:
        raise PermissionDenied('Authentication is required.')

    meta = (
        Booking.objects.values('id', 'event_id', 'leader_id', 'status')
        .filter(pk=booking_id)
        .first()
    )
    if meta is None:
        raise Http404('Booking not found.')
    if meta['leader_id'] != user.id:
        raise PermissionDenied('You do not own this booking.')

    def _load_full_booking() -> Booking:
        return (
            Booking.objects.select_related('event', 'ticket')
            .prefetch_related('members', 'payments', 'order_attempts', 'event__assigned_coordinators')
            .get(pk=booking_id)
        )

    if meta['status'] == Booking.Status.CONFIRMED:
        return {
            'booking': _load_full_booking(),
            'sync_outcome': Booking.Status.CONFIRMED,
            'gateway_checked': False,
            'gateway_reachable': True,
            'gateway_payment_state': 'captured',
            'message': 'Payment confirmed. Your official QR pass is ready.',
            'ineligible': False,
        }

    if meta['status'] not in {Booking.Status.PENDING_PAYMENT, Booking.Status.PAYMENT_UNCERTAIN}:
        current = _load_full_booking()
        if current.status == Booking.Status.MANUAL_REVIEW_REQUIRED:
            detail = (
                'Payment requires administrator review. Do not attempt payment again; '
                'contact Film Club REC organizers with your booking reference.'
            )
        else:
            detail = (
                'Payment not completed — a new reservation is required before checking or '
                'retrying payment.'
            )
        return {
            'booking': current,
            'sync_outcome': current.status,
            'gateway_checked': False,
            'gateway_reachable': True,
            'gateway_payment_state': 'none',
            'message': detail,
            'ineligible': True,
        }

    stats = reconcile_single_booking_outside_lock(booking_id=booking_id)
    refreshed = _load_full_booking()

    payments_list = list(refreshed.payments.all())
    attempts_list = list(refreshed.order_attempts.all())
    has_authorized = any(p.status == Payment.Status.AUTHORIZED for p in payments_list)
    has_created = any(p.status == Payment.Status.CREATED for p in payments_list)
    has_ambiguous_attempt = any(
        a.status in {PaymentOrderAttempt.Status.IN_PROGRESS, PaymentOrderAttempt.Status.AMBIGUOUS}
        for a in attempts_list
    )

    gateway_checked = bool(has_created or has_authorized or has_ambiguous_attempt or stats['recovered_orders'] or stats['confirmed'] or stats['errors'])
    gateway_reachable = stats['errors'] == 0

    if refreshed.status == Booking.Status.CONFIRMED:
        outcome = Booking.Status.CONFIRMED
        gw_state = 'captured'
        msg = 'Payment confirmed. Your official QR pass is ready.'
    elif refreshed.status == Booking.Status.MANUAL_REVIEW_REQUIRED:
        outcome = Booking.Status.MANUAL_REVIEW_REQUIRED
        gw_state = 'manual_review'
        msg = (
            'Payment requires administrator review. Do not attempt payment again; '
            'contact Film Club REC organizers with your booking reference.'
        )
    elif refreshed.status in {Booking.Status.EXPIRED, Booking.Status.PAYMENT_FAILED}:
        outcome = refreshed.status
        gw_state = 'failed' if refreshed.status == Booking.Status.PAYMENT_FAILED else 'none'
        msg = 'Payment not completed — a new reservation is required to lock a seat and continue.'
    elif not gateway_reachable:
        outcome = Booking.Status.PAYMENT_UNCERTAIN
        gw_state = 'unknown'
        msg = (
            'Payment verification in progress: Razorpay is temporarily unreachable. Your seat '
            'hold remains protected — do not pay again. Try Check Payment Status shortly.'
        )
    elif has_authorized:
        outcome = Booking.Status.PAYMENT_UNCERTAIN
        gw_state = 'authorized'
        msg = (
            'Payment verification in progress: your payment is authorized and awaiting settlement. '
            'Your reservation remains protected — do not pay again.'
        )
    elif refreshed.status == Booking.Status.PAYMENT_UNCERTAIN or has_ambiguous_attempt:
        outcome = Booking.Status.PAYMENT_UNCERTAIN
        gw_state = 'created' if has_created else 'unknown'
        msg = (
            'Payment verification in progress. Do not attempt payment again while your previous '
            'transaction is being checked with Razorpay.'
        )
    elif has_created:
        outcome = Booking.Status.PENDING_PAYMENT
        gw_state = 'awaiting_payment'
        msg = (
            'Your seat reservation is active, and Razorpay has not yet reported a completed payment. '
            'If money was debited, wait a moment and click Check Payment Status before retrying.'
        )
    else:
        outcome = Booking.Status.PENDING_PAYMENT
        gw_state = 'none'
        msg = 'No payment attempt is active yet. Proceed to checkout within your active hold.'

    return {
        'booking': refreshed,
        'sync_outcome': outcome,
        'gateway_checked': gateway_checked,
        'gateway_reachable': gateway_reachable,
        'gateway_payment_state': gw_state,
        'message': msg,
        'ineligible': False,
    }
