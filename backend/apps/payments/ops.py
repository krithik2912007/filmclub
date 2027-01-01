from datetime import timedelta
from typing import Any
from django.db.models import Count, F, Q
from django.utils import timezone

from apps.accounts.models import User
from apps.bookings.models import Booking
from apps.bookings.services import annotate_event_occupancy
from apps.events.models import Event
from apps.notifications.models import EmailOutbox
from common.observability import sanitize_log_text
from .models import FinancialEvent, OpsAlertState, Payment, PaymentOrderAttempt, ReconciliationRun, WebhookEvent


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
        Q(processed=False) | (~Q(processing_error='') & Q(reviewed_at__isnull=True))
    )
    failed_webhooks_count = int(failed_webhook_qs.count())
    unprocessed_webhooks_count = int(WebhookEvent.objects.filter(processed=False).count())
    handled_unreviewed_webhooks_count = int(
        WebhookEvent.objects.filter(processed=True, reviewed_at__isnull=True)
        .exclude(processing_error='')
        .count()
    )
    reviewed_webhooks_count = int(
        WebhookEvent.objects.filter(reviewed_at__isnull=False).count()
    )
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

    alert_states = {state.alert_code: state for state in OpsAlertState.objects.all()}

    def _append_alert(
        *,
        code: str,
        severity: str,
        title: str,
        detail: str,
        count: int,
        earliest_dt,
        latest_dt=None,
        affected_refs: list[str] | None = None,
    ) -> None:
        state = alert_states.get(code)
        first_dt = (
            state.first_detected_at
            if state and state.is_active and state.first_detected_at
            else earliest_dt
        )
        alerts.append(
            {
                'code': code,
                'severity': severity,
                'title': title,
                'detail': detail,
                'count': int(count),
                'oldest_age_minutes': _age_minutes(earliest_dt, now),
                'affected_refs': [ref for ref in (affected_refs or []) if ref][:10],
                'first_detected_at': first_dt.isoformat() if first_dt else None,
                'latest_occurrence_at': (latest_dt or earliest_dt).isoformat()
                if (latest_dt or earliest_dt)
                else None,
                'investigation_state': 'ACTIVE',
                'last_notified_at': (
                    state.last_notified_at.isoformat() if state and state.last_notified_at else None
                ),
                'last_delivery_status': state.last_delivery_status if state else None,
            }
        )

    alerts: list[dict[str, Any]] = []
    if manual_review_bookings > 0:
        manual_review_latest_at = (
            manual_review_qs.order_by('-updated_at').values_list('updated_at', flat=True).first()
        )
        manual_review_refs = list(
            manual_review_qs.order_by('-updated_at').values_list('booking_ref', flat=True)[:10]
        )
        _append_alert(
            code='MANUAL_REVIEW_REQUIRED',
            severity='CRITICAL',
            title='Manual-Review Bookings Require Organizer Attention',
            detail=f'{manual_review_bookings} booking(s) flagged in MANUAL_REVIEW_REQUIRED.',
            count=manual_review_bookings,
            earliest_dt=oldest_manual_review_at,
            latest_dt=manual_review_latest_at,
            affected_refs=manual_review_refs,
        )
    if unresolved_financial_events > 0:
        unresolved_fin_latest_at = (
            unresolved_fin_qs.order_by('-created_at').values_list('created_at', flat=True).first()
        )
        unresolved_fin_refs = [
            b_ref or gw_id or ext_id
            for b_ref, gw_id, ext_id in unresolved_fin_qs.order_by('-created_at').values_list(
                'booking__booking_ref', 'gateway_entity_id', 'external_event_id'
            )[:10]
        ]
        _append_alert(
            code='UNRESOLVED_FINANCIAL_EVENTS',
            severity='CRITICAL',
            title='Unresolved Gateway Financial Events',
            detail=f'{unresolved_financial_events} unresolved gateway refund/dispute/webhook event(s) require inspection.',
            count=unresolved_financial_events,
            earliest_dt=oldest_unresolved_fin_at,
            latest_dt=unresolved_fin_latest_at,
            affected_refs=unresolved_fin_refs,
        )
    if ambiguous_order_attempts > 0:
        ambiguous_latest_at = (
            ambiguous_qs.order_by('-created_at').values_list('created_at', flat=True).first()
        )
        ambiguous_refs = list(
            ambiguous_qs.order_by('-created_at').values_list('booking__booking_ref', flat=True)[:10]
        )
        _append_alert(
            code='AMBIGUOUS_ORDER_ATTEMPTS',
            severity='CRITICAL',
            title='Ambiguous Order Creation Attempts Detected',
            detail=f'{ambiguous_order_attempts} PaymentOrderAttempt record(s) in AMBIGUOUS state pending receipt recovery.',
            count=ambiguous_order_attempts,
            earliest_dt=oldest_ambiguous_at,
            latest_dt=ambiguous_latest_at,
            affected_refs=ambiguous_refs,
        )
    if authorized_over_12h > 0:
        overdue_auth_qs = authorized_qs.filter(created_at__lte=now - timedelta(hours=12))
        overdue_latest_at = (
            overdue_auth_qs.order_by('-created_at').values_list('created_at', flat=True).first()
        )
        overdue_auth_refs = list(
            overdue_auth_qs.order_by('created_at').values_list('booking__booking_ref', flat=True)[:10]
        )
        _append_alert(
            code='AUTHORIZED_PAYMENT_OVERDUE',
            severity='HIGH',
            title='Authorized Payments Older Than 12 Hours (Capture Window Check Required)',
            detail=(
                f'{authorized_over_12h} authorized uncaptured payment(s) exceed 12h '
                f'(oldest: {oldest_auth_age_hours}h). Verify capture and auto-refund timing '
                'for the specific payment method in Razorpay Dashboard.'
            ),
            count=authorized_over_12h,
            earliest_dt=oldest_auth_at,
            latest_dt=overdue_latest_at,
            affected_refs=overdue_auth_refs,
        )
    if failed_webhooks_count > 0:
        failed_webhook_latest_at = (
            failed_webhook_qs.order_by('-received_at').values_list('received_at', flat=True).first()
        )
        failed_webhook_refs = list(
            failed_webhook_qs.order_by('-received_at').values_list('event_id', flat=True)[:10]
        )
        _append_alert(
            code='WEBHOOK_PROCESSING_FAILED',
            severity='CRITICAL',
            title='Webhook Processing Failures / Unreviewed Errors',
            detail=(
                f'{failed_webhooks_count} webhook event(s) require attention '
                f'({unprocessed_webhooks_count} unprocessed, {handled_unreviewed_webhooks_count} handled unreviewed).'
            ),
            count=failed_webhooks_count,
            earliest_dt=oldest_failed_webhook_at,
            latest_dt=failed_webhook_latest_at,
            affected_refs=failed_webhook_refs,
        )
    if latest_run is not None and (
        latest_run.status == ReconciliationRun.Status.FAILED or latest_run.error_count > 0
    ):
        _append_alert(
            code='RECONCILIATION_FAILED',
            severity='CRITICAL',
            title='Latest Payment Reconciliation Run Had Errors',
            detail=(
                f'Latest run recorded {latest_run.error_count} error(s)'
                f'{": " + ", ".join(latest_run.error_classifications or []) if latest_run.error_classifications else "."}'
            ),
            count=int(latest_run.error_count or 1),
            earliest_dt=latest_run.completed_at or latest_run.started_at,
            affected_refs=[str(latest_run.id)],
        )
    if reconcile_is_stale:
        oldest_open_event_at = (
            Event.objects.filter(is_published=True, is_registration_open=True)
            .order_by('updated_at')
            .values_list('updated_at', flat=True)
            .first()
        )
        stale_dt = (
            last_successful_run.completed_at
            if last_successful_run and last_successful_run.completed_at
            else oldest_open_event_at
        )
        _append_alert(
            code='RECONCILIATION_STALE',
            severity='CRITICAL',
            title='No Successful Reconciliation Within 15 Minutes During Active Registration',
            detail=(
                f'Last successful reconciliation was {reconcile_stale_minutes} minutes ago.'
                if reconcile_stale_minutes is not None
                else 'No successful reconciliation run recorded yet while registrations are open.'
            ),
            count=1,
            earliest_dt=stale_dt,
            affected_refs=[str(last_successful_run.id)] if last_successful_run else [],
        )
    if stale_uncertain_bookings > 0:
        stale_uncertain_latest_at = (
            stale_uncertain_qs.order_by('-updated_at').values_list('updated_at', flat=True).first()
        )
        stale_uncertain_refs = list(
            stale_uncertain_qs.order_by('-updated_at').values_list('booking_ref', flat=True)[:10]
        )
        _append_alert(
            code='PAYMENT_UNCERTAIN_STALE',
            severity='WARNING',
            title='Uncertain Bookings Pending Over 10 Minutes',
            detail=f'{stale_uncertain_bookings} PAYMENT_UNCERTAIN booking(s) past hold deadline for > 10 minutes.',
            count=stale_uncertain_bookings,
            earliest_dt=(
                oldest_stale_uncertain_row['reservation_expires_at']
                or oldest_stale_uncertain_row['updated_at']
                if oldest_stale_uncertain_row
                else None
            ),
            latest_dt=stale_uncertain_latest_at,
            affected_refs=stale_uncertain_refs,
        )
    if outbox_counts['exhausted_max_attempts'] > 0:
        exhausted_qs = EmailOutbox.objects.filter(
            status=EmailOutbox.Status.FAILED,
            attempts__gte=F('max_attempts'),
        )
        exhausted_latest_at = (
            exhausted_qs.order_by('-created_at').values_list('created_at', flat=True).first()
        )
        exhausted_refs = [
            b_ref or tpl
            for b_ref, tpl in exhausted_qs.order_by('-created_at').values_list(
                'booking__booking_ref', 'template_key'
            )[:10]
        ]
        _append_alert(
            code='OUTBOX_EXHAUSTED_RETRIES',
            severity='WARNING',
            title='Email Outbox Retries Exhausted',
            detail=f"{outbox_counts['exhausted_max_attempts']} email(s) exhausted max retry attempts.",
            count=outbox_counts['exhausted_max_attempts'],
            earliest_dt=oldest_exhausted_outbox_at,
            latest_dt=exhausted_latest_at,
            affected_refs=exhausted_refs,
        )
    if outbox_counts['expired_leases'] > 0:
        expired_lease_qs = EmailOutbox.objects.filter(
            status=EmailOutbox.Status.PROCESSING,
            locked_until__lte=now,
        )
        expired_lease_latest_at = (
            expired_lease_qs.order_by('-locked_until').values_list('locked_until', flat=True).first()
        )
        expired_lease_refs = [
            b_ref or tpl
            for b_ref, tpl in expired_lease_qs.order_by('locked_until').values_list(
                'booking__booking_ref', 'template_key'
            )[:10]
        ]
        _append_alert(
            code='OUTBOX_EXPIRED_LEASES',
            severity='WARNING',
            title='Expired Email Outbox Processing Leases',
            detail=f"{outbox_counts['expired_leases']} outbox lease(s) expired mid-processing and await recovery flush.",
            count=outbox_counts['expired_leases'],
            earliest_dt=oldest_expired_lease_at,
            latest_dt=expired_lease_latest_at,
            affected_refs=expired_lease_refs,
        )

    acknowledged_financial_events = int(
        FinancialEvent.objects.filter(
            resolution_status=FinancialEvent.ResolutionStatus.ACKNOWLEDGED
        ).count()
    )

    return {
        'outbox': outbox_counts,
        'stale_pending_bookings': stale_pending_bookings,
        'uncertain_bookings': uncertain_bookings,
        'stale_uncertain_bookings': stale_uncertain_bookings,
        'manual_review_bookings': manual_review_bookings,
        'ambiguous_order_attempts': ambiguous_order_attempts,
        'unresolved_financial_events': unresolved_financial_events,
        'acknowledged_financial_events': acknowledged_financial_events,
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
            'handled_unreviewed_count': handled_unreviewed_webhooks_count,
            'reviewed_count': reviewed_webhooks_count,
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


def build_advisory_operational_warnings(
    *,
    now=None,
    include_user_warnings: bool = False,
) -> list[dict[str, Any]]:
    """
    Build dashboard-only Event Capacity, Schedule, and Coordinator Permission warnings
    without injecting non-payment alerts into `ops_alert_check`.
    """
    now = now or timezone.now()
    warnings: list[dict[str, Any]] = []

    events_qs = annotate_event_occupancy(
        Event.objects.prefetch_related('assigned_coordinators')
    ).order_by('display_order', 'id')

    full_events: list[str] = []
    near_full_events: list[str] = []
    unassigned_open_events: list[str] = []
    unscheduled_open_events: list[str] = []

    for ev in events_qs:
        if ev.is_published and ev.is_registration_open:
            occupied = (
                int(getattr(ev, 'annotated_occupied_participants', 0) or 0)
                if ev.capacity_unit == Event.CapacityUnit.PARTICIPANTS
                else int(getattr(ev, 'annotated_occupied_bookings', 0) or 0)
            )
            if ev.capacity is not None and ev.capacity > 0:
                if occupied >= ev.capacity:
                    full_events.append(ev.slug)
                elif occupied / ev.capacity >= 0.85:
                    near_full_events.append(ev.slug)
            if not list(ev.assigned_coordinators.all()):
                unassigned_open_events.append(ev.slug)
            if not ev.is_schedule_published or ev.day == Event.FestivalDay.UNSCHEDULED:
                unscheduled_open_events.append(ev.slug)

    if full_events:
        warnings.append(
            {
                'code': 'EVENT_CAPACITY_REACHED',
                'severity': 'WARNING',
                'title': 'Open Event(s) Reached Full Capacity',
                'detail': f'{len(full_events)} open event(s) are at 100% seat/booking capacity.',
                'count': len(full_events),
                'affected_refs': full_events[:10],
                'investigation_state': 'ACTIVE',
                'target_tab': 'events',
            }
        )
    if near_full_events:
        warnings.append(
            {
                'code': 'EVENT_CAPACITY_NEAR_LIMIT',
                'severity': 'INFORMATIONAL',
                'title': 'Open Event(s) Above 85% Capacity',
                'detail': f'{len(near_full_events)} open event(s) have reached >=85% capacity.',
                'count': len(near_full_events),
                'affected_refs': near_full_events[:10],
                'investigation_state': 'MONITORING',
                'target_tab': 'events',
            }
        )
    if unassigned_open_events:
        warnings.append(
            {
                'code': 'EVENT_NO_COORDINATOR_ASSIGNED',
                'severity': 'WARNING',
                'title': 'Open Event(s) Without Assigned Coordinators',
                'detail': f'{len(unassigned_open_events)} open event(s) currently have no assigned EVENT_COORDINATOR.',
                'count': len(unassigned_open_events),
                'affected_refs': unassigned_open_events[:10],
                'investigation_state': 'ACTIVE',
                'target_tab': 'events',
            }
        )
    if unscheduled_open_events:
        warnings.append(
            {
                'code': 'EVENT_SCHEDULE_UNPUBLISHED',
                'severity': 'INFORMATIONAL',
                'title': 'Open Event(s) Missing Published Schedule',
                'detail': f'{len(unscheduled_open_events)} open event(s) have unpublished or unconfirmed schedule slots.',
                'count': len(unscheduled_open_events),
                'affected_refs': unscheduled_open_events[:10],
                'investigation_state': 'MONITORING',
                'target_tab': 'events',
            }
        )

    if include_user_warnings:
        unassigned_coordinators = list(
            User.objects.filter(role=User.Role.EVENT_COORDINATOR, coordinated_events__isnull=True)
            .order_by('email')
            .values_list('email', flat=True)[:10]
        )
        if unassigned_coordinators:
            warnings.append(
                {
                    'code': 'COORDINATOR_UNASSIGNED_USER',
                    'severity': 'WARNING',
                    'title': 'Event Coordinator Account(s) Have No Assigned Events',
                    'detail': f'{len(unassigned_coordinators)} EVENT_COORDINATOR user(s) have zero assigned events.',
                    'count': len(unassigned_coordinators),
                    'affected_refs': unassigned_coordinators,
                    'investigation_state': 'ACTIVE',
                    'target_tab': 'roles',
                }
            )
        unverified_staff = list(
            User.objects.filter(
                role__in=[
                    User.Role.VOLUNTEER,
                    User.Role.EVENT_COORDINATOR,
                    User.Role.FINANCE_ADMIN,
                    User.Role.TECH_ADMIN,
                    User.Role.SUPER_ADMIN,
                ],
                is_verified=False,
            )
            .order_by('email')
            .values_list('email', flat=True)[:10]
        )
        if unverified_staff:
            warnings.append(
                {
                    'code': 'STAFF_USER_UNVERIFIED',
                    'severity': 'WARNING',
                    'title': 'Staff Account(s) Pending Email Verification',
                    'detail': f'{len(unverified_staff)} elevated/staff account(s) have unverified email addresses.',
                    'count': len(unverified_staff),
                    'affected_refs': unverified_staff,
                    'investigation_state': 'ACTIVE',
                    'target_tab': 'roles',
                }
            )

    return warnings

