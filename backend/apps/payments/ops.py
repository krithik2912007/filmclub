from datetime import timedelta
from typing import Any
from django.db.models import Count, F, Q
from django.utils import timezone

from apps.bookings.models import Booking
from apps.events.models import Event
from apps.notifications.models import EmailOutbox
from common.observability import sanitize_log_text
from .models import FinancialEvent, Payment, PaymentOrderAttempt, ReconciliationRun, WebhookEvent


def _age_minutes(dt, now) -> float | None:
    if dt is None:
        return None
    return round(max(0.0, (now - dt).total_seconds() / 60.0), 1)


def serialize_reconciliation_run(run: ReconciliationRun | None) -> dict[str, Any] | None:
    if run is None:
        return None
    return {
        'id': str(run.id),
        'trigger': run.trigger,
        'status': run.status,
        'worker_id': run.worker_id,
        'older_than_minutes': run.older_than_minutes,
        'max_bookings': run.max_bookings,
        'started_at': run.started_at.isoformat() if run.started_at else None,
        'completed_at': run.completed_at.isoformat() if run.completed_at else None,
        'checked_count': int(run.checked_count),
        'confirmed_count': int(run.confirmed_count),
        'manual_review_count': int(run.manual_review_count),
        'uncertain_count': int(run.uncertain_count),
        'expired_count': int(run.expired_count),
        'recovered_orders_count': int(run.recovered_orders_count),
        'error_count': int(run.error_count),
        'error_classifications': list(run.error_classifications or []),
        'last_error': sanitize_log_text(run.last_error or ''),
    }


def build_payment_ops_telemetry(*, now=None) -> dict[str, Any]:
    """
    Build authoritative, PII-free, secret-free operational & payment health metrics and alerts
    for Admin, Finance Admin, and Technical Admin dashboards.
    """
    now = now or timezone.now()

    outbox_agg = EmailOutbox.objects.aggregate(
        pending=Count('id', filter=Q(status=EmailOutbox.Status.PENDING)),
        processing=Count('id', filter=Q(status=EmailOutbox.Status.PROCESSING)),
        sent=Count('id', filter=Q(status=EmailOutbox.Status.SENT)),
        failed=Count('id', filter=Q(status=EmailOutbox.Status.FAILED)),
        expired=Count('id', filter=Q(status=EmailOutbox.Status.EXPIRED)),
        expired_leases=Count(
            'id',
            filter=Q(status=EmailOutbox.Status.PROCESSING, locked_until__lte=now),
        ),
        due_retries=Count(
            'id',
            filter=Q(
                status=EmailOutbox.Status.FAILED,
                attempts__lt=F('max_attempts'),
            )
            & (Q(next_retry_at__isnull=True) | Q(next_retry_at__lte=now)),
        ),
        exhausted_max_attempts=Count(
            'id',
            filter=Q(status=EmailOutbox.Status.FAILED, attempts__gte=F('max_attempts')),
        ),
    )
    outbox_counts = {k: int(v or 0) for k, v in outbox_agg.items()}

    stale_pending_bookings = int(
        Booking.objects.filter(
            status=Booking.Status.PENDING_PAYMENT,
            reservation_expires_at__lte=now,
        ).count()
    )
    uncertain_qs = Booking.objects.filter(status=Booking.Status.PAYMENT_UNCERTAIN)
    uncertain_bookings = int(uncertain_qs.count())
    stale_uncertain_cutoff = now - timedelta(minutes=10)
    stale_uncertain_qs = uncertain_qs.filter(
        Q(reservation_expires_at__lte=stale_uncertain_cutoff)
        | Q(reservation_expires_at__isnull=True, updated_at__lte=stale_uncertain_cutoff)
    )
    stale_uncertain_bookings = int(stale_uncertain_qs.count())
    oldest_stale_uncertain_row = stale_uncertain_qs.order_by(
        'reservation_expires_at', 'updated_at'
    ).values('reservation_expires_at', 'updated_at').first()
    oldest_stale_uncertain_min = (
        _age_minutes(
            oldest_stale_uncertain_row['reservation_expires_at']
            or oldest_stale_uncertain_row['updated_at'],
            now,
        )
        if oldest_stale_uncertain_row
        else None
    )

    manual_review_qs = Booking.objects.filter(status=Booking.Status.MANUAL_REVIEW_REQUIRED)
    manual_review_bookings = int(manual_review_qs.count())
    oldest_manual_review_at = (
        manual_review_qs.order_by('updated_at').values_list('updated_at', flat=True).first()
    )

    ambiguous_qs = PaymentOrderAttempt.objects.filter(status=PaymentOrderAttempt.Status.AMBIGUOUS)
    ambiguous_order_attempts = int(ambiguous_qs.count())
    oldest_ambiguous_at = (
        ambiguous_qs.order_by('created_at').values_list('created_at', flat=True).first()
    )

    unresolved_fin_qs = FinancialEvent.objects.filter(
        resolution_status=FinancialEvent.ResolutionStatus.UNRESOLVED
    )
    unresolved_financial_events = int(unresolved_fin_qs.count())
    oldest_unresolved_fin_at = (
        unresolved_fin_qs.order_by('created_at').values_list('created_at', flat=True).first()
    )

    authorized_qs = Payment.objects.filter(status=Payment.Status.AUTHORIZED).order_by('created_at')
    authorized_count = int(authorized_qs.count())
    oldest_auth = authorized_qs.values('created_at').first()
    oldest_auth_at = oldest_auth['created_at'] if oldest_auth else None
    oldest_auth_age_hours = (
        round(max(0.0, (now - oldest_auth_at).total_seconds() / 3600.0), 2)
        if oldest_auth_at
        else None
    )
    authorized_over_12h = int(
        authorized_qs.filter(created_at__lte=now - timedelta(hours=12)).count()
    )
    authorized_approaching_72h = int(
        authorized_qs.filter(created_at__lte=now - timedelta(hours=48)).count()
    )

    failed_webhook_qs = WebhookEvent.objects.filter(
        Q(processed=False) | ~Q(processing_error='')
    )
    failed_webhooks_count = int(failed_webhook_qs.count())
    unprocessed_webhooks_count = int(WebhookEvent.objects.filter(processed=False).count())
    oldest_failed_webhook_at = (
        failed_webhook_qs.order_by('received_at').values_list('received_at', flat=True).first()
    )
    oldest_exhausted_outbox_at = (
        EmailOutbox.objects.filter(status=EmailOutbox.Status.FAILED, attempts__gte=F('max_attempts'))
        .order_by('created_at')
        .values_list('created_at', flat=True)
        .first()
    )
    oldest_expired_lease_at = (
        EmailOutbox.objects.filter(status=EmailOutbox.Status.PROCESSING, locked_until__lte=now)
        .order_by('locked_until')
        .values_list('locked_until', flat=True)
        .first()
    )

    latest_run = (
        ReconciliationRun.objects.exclude(status=ReconciliationRun.Status.SKIPPED_OVERLAP)
        .order_by('-started_at')
        .first()
    )
    last_successful_run = (
        ReconciliationRun.objects.filter(
            status__in=[ReconciliationRun.Status.SUCCEEDED, ReconciliationRun.Status.STOPPED_EARLY],
            error_count=0,
            completed_at__isnull=False,
        )
        .order_by('-completed_at')
        .first()
    )
    latest_error_run = (
        ReconciliationRun.objects.filter(
            Q(status=ReconciliationRun.Status.FAILED) | Q(error_count__gt=0)
        )
        .order_by('-started_at')
        .first()
    )

    active_registration = Event.objects.filter(
        is_published=True,
        is_registration_open=True,
    ).exists()
    reconcile_stale_minutes = None
    reconcile_is_stale = False
    if last_successful_run and last_successful_run.completed_at:
        reconcile_stale_minutes = round(
            max(0.0, (now - last_successful_run.completed_at).total_seconds() / 60.0),
            1,
        )
        reconcile_is_stale = active_registration and reconcile_stale_minutes > 15.0
    else:
        reconcile_is_stale = active_registration

    alerts: list[dict[str, Any]] = []
    if manual_review_bookings > 0:
        alerts.append(
            {
                'code': 'MANUAL_REVIEW_REQUIRED',
                'severity': 'CRITICAL',
                'title': 'Manual-Review Bookings Require Organizer Attention',
                'detail': f'{manual_review_bookings} booking(s) flagged in MANUAL_REVIEW_REQUIRED.',
                'count': manual_review_bookings,
                'oldest_age_minutes': _age_minutes(oldest_manual_review_at, now),
            }
        )
    if unresolved_financial_events > 0:
        alerts.append(
            {
                'code': 'UNRESOLVED_FINANCIAL_EVENTS',
                'severity': 'CRITICAL',
                'title': 'Unresolved Gateway Financial Events',
                'detail': f'{unresolved_financial_events} unresolved gateway refund/dispute/webhook event(s) require inspection.',
                'count': unresolved_financial_events,
                'oldest_age_minutes': _age_minutes(oldest_unresolved_fin_at, now),
            }
        )
    if ambiguous_order_attempts > 0:
        alerts.append(
            {
                'code': 'AMBIGUOUS_ORDER_ATTEMPTS',
                'severity': 'CRITICAL',
                'title': 'Ambiguous Order Creation Attempts Detected',
                'detail': f'{ambiguous_order_attempts} PaymentOrderAttempt record(s) in AMBIGUOUS state pending receipt recovery.',
                'count': ambiguous_order_attempts,
                'oldest_age_minutes': _age_minutes(oldest_ambiguous_at, now),
            }
        )
    if authorized_over_12h > 0:
        alerts.append(
            {
                'code': 'AUTHORIZED_PAYMENT_OVERDUE',
                'severity': 'HIGH',
                'title': 'Authorized Payments Older Than 12 Hours (Approaching Gateway Auto-Refund)',
                'detail': (
                    f'{authorized_over_12h} authorized uncaptured payment(s) exceed 12h '
                    f'(oldest: {oldest_auth_age_hours}h; Razorpay auto-refunds uncaptured payments after 72h).'
                ),
                'count': authorized_over_12h,
                'oldest_age_minutes': _age_minutes(oldest_auth_at, now),
            }
        )
    if failed_webhooks_count > 0:
        alerts.append(
            {
                'code': 'WEBHOOK_PROCESSING_FAILED',
                'severity': 'CRITICAL',
                'title': 'Webhook Processing Failures / Errors Recorded',
                'detail': f'{failed_webhooks_count} webhook event(s) failed or recorded processing errors ({unprocessed_webhooks_count} unprocessed).',
                'count': failed_webhooks_count,
                'oldest_age_minutes': _age_minutes(oldest_failed_webhook_at, now),
            }
        )
    if latest_run is not None and (
        latest_run.status == ReconciliationRun.Status.FAILED or latest_run.error_count > 0
    ):
        alerts.append(
            {
                'code': 'RECONCILIATION_FAILED',
                'severity': 'CRITICAL',
                'title': 'Latest Payment Reconciliation Run Had Errors',
                'detail': (
                    f'Latest run recorded {latest_run.error_count} error(s)'
                    f'{": " + ", ".join(latest_run.error_classifications or []) if latest_run.error_classifications else "."}'
                ),
                'count': int(latest_run.error_count or 1),
                'oldest_age_minutes': _age_minutes(latest_run.completed_at or latest_run.started_at, now),
            }
        )
    if reconcile_is_stale:
        oldest_open_event_at = (
            Event.objects.filter(is_published=True, is_registration_open=True)
            .order_by('updated_at')
            .values_list('updated_at', flat=True)
            .first()
        )
        alerts.append(
            {
                'code': 'RECONCILIATION_STALE',
                'severity': 'CRITICAL',
                'title': 'No Successful Reconciliation Within 15 Minutes During Active Registration',
                'detail': (
                    f'Last successful reconciliation was {reconcile_stale_minutes} minutes ago.'
                    if reconcile_stale_minutes is not None
                    else 'No successful reconciliation run recorded yet while registrations are open.'
                ),
                'count': 1,
                'oldest_age_minutes': (
                    reconcile_stale_minutes
                    if reconcile_stale_minutes is not None
                    else _age_minutes(oldest_open_event_at, now)
                ),
            }
        )
    if stale_uncertain_bookings > 0:
        alerts.append(
            {
                'code': 'PAYMENT_UNCERTAIN_STALE',
                'severity': 'WARNING',
                'title': 'Uncertain Bookings Pending Over 10 Minutes',
                'detail': f'{stale_uncertain_bookings} PAYMENT_UNCERTAIN booking(s) past hold deadline for > 10 minutes.',
                'count': stale_uncertain_bookings,
                'oldest_age_minutes': oldest_stale_uncertain_min,
            }
        )
    if outbox_counts['exhausted_max_attempts'] > 0:
        alerts.append(
            {
                'code': 'OUTBOX_EXHAUSTED_RETRIES',
                'severity': 'WARNING',
                'title': 'Email Outbox Retries Exhausted',
                'detail': f"{outbox_counts['exhausted_max_attempts']} email(s) exhausted max retry attempts.",
                'count': outbox_counts['exhausted_max_attempts'],
                'oldest_age_minutes': _age_minutes(oldest_exhausted_outbox_at, now),
            }
        )
    if outbox_counts['expired_leases'] > 0:
        alerts.append(
            {
                'code': 'OUTBOX_EXPIRED_LEASES',
                'severity': 'WARNING',
                'title': 'Expired Email Outbox Processing Leases',
                'detail': f"{outbox_counts['expired_leases']} outbox lease(s) expired mid-processing and await recovery flush.",
                'count': outbox_counts['expired_leases'],
                'oldest_age_minutes': _age_minutes(oldest_expired_lease_at, now),
            }
        )

    return {
        'outbox': outbox_counts,
        'stale_pending_bookings': stale_pending_bookings,
        'uncertain_bookings': uncertain_bookings,
        'stale_uncertain_bookings': stale_uncertain_bookings,
        'manual_review_bookings': manual_review_bookings,
        'ambiguous_order_attempts': ambiguous_order_attempts,
        'unresolved_financial_events': unresolved_financial_events,
        'authorized_payments': {
            'count': authorized_count,
            'over_12h_count': authorized_over_12h,
            'approaching_72h_count': authorized_approaching_72h,
            'oldest_created_at': oldest_auth_at.isoformat() if oldest_auth_at else None,
            'oldest_age_hours': oldest_auth_age_hours,
        },
        'failed_webhooks': {
            'total_error_or_unprocessed': failed_webhooks_count,
            'unprocessed_count': unprocessed_webhooks_count,
        },
        'reconciliation': {
            'active_registration': active_registration,
            'stale_over_15m': reconcile_is_stale,
            'minutes_since_last_success': reconcile_stale_minutes,
            'last_successful_run': serialize_reconciliation_run(last_successful_run),
            'latest_run': serialize_reconciliation_run(latest_run),
            'latest_error_run': serialize_reconciliation_run(latest_error_run),
        },
        'alerts': alerts,
    }

