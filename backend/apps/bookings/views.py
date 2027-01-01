import csv
import re
from django.db.models import Exists, OuterRef, Q, TextField
from django.db.models.functions import Cast
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import generics, status
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.audit.models import AuditLog
from apps.audit.services import log_audit_event
from apps.events.models import Event
from apps.notifications.models import EmailOutbox
from apps.payments.models import FinancialEvent, Payment, PaymentOrderAttempt, ReconciliationRun, WebhookEvent
from apps.payments.ops import serialize_reconciliation_run
from apps.payments.serializers import AdminFinancialEventSerializer, AdminPaymentOrderAttemptSerializer
from apps.tickets.models import CheckInLog
from common.observability import sanitize_log_text
from common.permissions import IsAnyOperationsAdmin, IsFinanceAdmin, is_coordinator_only
from common.throttling import ResilientScopedRateThrottle
from .models import Booking, BookingMember
from .serializers import (
    AdminBookingSerializer,
    BookingCreateSerializer,
    BookingResumeSerializer,
    BookingSerializer,
    BookingUpdateSerializer,
    annotate_booking_payment_flags,
)
from .services import (
    BookingConflictError,
    create_booking_with_members,
    resume_booking_reservation,
    update_unpaid_booking,
)


def _safe_csv_cell(value: object) -> str:
    text = '' if value is None else str(value)
    if text.startswith(('=', '+', '-', '@', '\t', '\r')):
        return f"'{text}"
    return text


class BookingCreateView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [ResilientScopedRateThrottle]
    throttle_scope = 'booking_create'

    def post(self, request):
        serializer = BookingCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            booking = create_booking_with_members(
                leader=request.user,
                event_slug=serializer.validated_data['event_slug'],
                team_name=serializer.validated_data['team_name'],
                submission_link=serializer.validated_data['submission_link'],
                members_data=serializer.validated_data['members'],
            )
        except BookingConflictError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)

        booking = annotate_booking_payment_flags(
            Booking.objects.select_related('event')
            .prefetch_related('members', 'event__assigned_coordinators')
        ).get(pk=booking.pk)
        return Response(
            BookingSerializer(booking, context={'request': request}).data,
            status=status.HTTP_201_CREATED,
        )


class MyBookingsListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = BookingSerializer
    pagination_class = None

    def get_queryset(self):
        return annotate_booking_payment_flags(
            Booking.objects.filter(leader=self.request.user)
            .select_related('event', 'ticket')
            .prefetch_related('members', 'event__assigned_coordinators')
            .order_by('-created_at')
        )


class MyBookingDetailView(generics.RetrieveUpdateAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = BookingSerializer
    lookup_field = 'id'
    http_method_names = ['get', 'patch', 'head', 'options']

    def get_queryset(self):
        return annotate_booking_payment_flags(
            Booking.objects.filter(leader=self.request.user)
            .select_related('event', 'ticket')
            .prefetch_related('members', 'event__assigned_coordinators')
        )

    def patch(self, request, *args, **kwargs):
        return self.partial_update(request, *args, **kwargs)

    def update(self, request, *args, **kwargs):
        self.get_object()
        serializer = BookingUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            booking = update_unpaid_booking(
                booking_id=kwargs['id'],
                user=request.user,
                team_name=serializer.validated_data['team_name'],
                submission_link=serializer.validated_data['submission_link'],
                members_data=serializer.validated_data['members'],
            )
        except BookingConflictError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        return Response(BookingSerializer(booking, context={'request': request}).data)


class MyBookingResumeView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [ResilientScopedRateThrottle]
    throttle_scope = 'booking_create'

    def post(self, request, id):
        serializer = BookingResumeSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        try:
            booking = resume_booking_reservation(
                booking_id=id,
                user=request.user,
                team_name=serializer.validated_data.get('team_name'),
                submission_link=serializer.validated_data.get('submission_link'),
                members_data=serializer.validated_data.get('members'),
            )
        except BookingConflictError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        return Response(BookingSerializer(booking, context={'request': request}).data)


class MyBookingSyncPaymentView(APIView):
    """
    Rate-limited participant self-reconciliation endpoint (`POST /api/bookings/<id>/sync-payment/`).
    Recovers captured/authorized/ambiguous gateway states truthfully without creating new orders.
    """

    permission_classes = [IsAuthenticated]
    throttle_classes = [ResilientScopedRateThrottle]
    throttle_scope = 'payment_sync'

    def post(self, request, id):
        from apps.payments.services import sync_booking_payment_status

        result = sync_booking_payment_status(booking_id=id, user=request.user)
        serialized_booking = BookingSerializer(result['booking'], context={'request': request}).data
        if result.get('ineligible'):
            return Response(
                {
                    'detail': result['message'],
                    'sync_outcome': result['sync_outcome'],
                    'gateway_checked': result['gateway_checked'],
                    'gateway_reachable': result['gateway_reachable'],
                    'gateway_payment_state': result['gateway_payment_state'],
                    'booking': serialized_booking,
                },
                status=status.HTTP_409_CONFLICT,
            )
        return Response(
            {
                'sync_outcome': result['sync_outcome'],
                'gateway_checked': result['gateway_checked'],
                'gateway_reachable': result['gateway_reachable'],
                'gateway_payment_state': result['gateway_payment_state'],
                'message': result['message'],
                'booking': serialized_booking,
            },
            status=status.HTTP_200_OK,
        )


def _filtered_admin_bookings_qs(request, *, prefetch_payments: bool = False):
    qs = annotate_booking_payment_flags(
        Booking.objects.select_related('event', 'ticket').order_by('-created_at')
    )
    if prefetch_payments:
        qs = qs.select_related('leader').prefetch_related('members', 'payments')
    else:
        qs = qs.prefetch_related('members')

    user = request.user
    event_slug = (request.query_params.get('event_slug') or '').strip()
    status_filter = (request.query_params.get('status') or '').strip()
    q = (request.query_params.get('q') or '').strip()

    if is_coordinator_only(user):
        assigned_sq = Event.assigned_coordinators.through.objects.filter(
            event_id=OuterRef('event_id'),
            user_id=user.pk,
        )
        qs = qs.filter(Exists(assigned_sq))
        if event_slug and not Event.objects.filter(slug=event_slug, assigned_coordinators=user).exists():
            raise PermissionDenied('You do not have access to bookings for this event.')

    if event_slug:
        qs = qs.filter(event__slug=event_slug)
    if status_filter:
        qs = qs.filter(status=status_filter)
    if q:
        member_match = BookingMember.objects.filter(
            booking_id=OuterRef('pk'),
            full_name__icontains=q,
        )
        qs = qs.filter(
            Q(booking_ref__icontains=q)
            | Q(team_name__icontains=q)
            | Q(leader__email__icontains=q)
            | Exists(member_match)
        )
    return qs


class AdminBookingListView(generics.ListAPIView):
    permission_classes = [IsAnyOperationsAdmin]
    serializer_class = AdminBookingSerializer

    def get_queryset(self):
        return _filtered_admin_bookings_qs(self.request, prefetch_payments=False)


class AdminBookingExportCSVView(APIView):
    permission_classes = [IsAnyOperationsAdmin]

    def get(self, request):
        include_finance_fields = not is_coordinator_only(request.user)
        bookings = _filtered_admin_bookings_qs(request, prefetch_payments=include_finance_fields)
        response = HttpResponse(content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = 'attachment; filename="filmfest2027-bookings.csv"'

        writer = csv.writer(response)
        headers = [
            'Booking Ref',
            'Event',
            'Status',
            'Mode',
            'Team Name',
            'Amount (INR)',
        ]
        if include_finance_fields:
            headers.append('Payment ID')
        headers.extend([
            'Ticket Code',
            'Ticket Status',
            'Member Count',
            'Leader Name',
            'Leader Email',
            'Leader Phone',
            'Leader College',
            'Roster',
            'Created At',
        ])
        writer.writerow(headers)

        for b in bookings:
            members = list(b.members.all())
            leader_member = next((m for m in members if m.is_leader), members[0] if members else None)
            captured_payment = (
                next((p for p in b.payments.all() if p.razorpay_payment_id), None)
                if include_finance_fields
                else None
            )
            ticket = getattr(b, 'ticket', None)
            roster = '; '.join(
                f'{m.full_name} <{m.email}> ({m.year_of_study + ", " if m.year_of_study else ""}{m.college})'
                for m in members
            )
            row = [
                _safe_csv_cell(b.booking_ref),
                _safe_csv_cell(b.event.official_name),
                _safe_csv_cell(b.status),
                _safe_csv_cell(b.booking_type),
                _safe_csv_cell(b.team_name),
                _safe_csv_cell(b.amount_rupees),
            ]
            if include_finance_fields:
                row.append(_safe_csv_cell(captured_payment.razorpay_payment_id if captured_payment else ''))
            row.extend([
                _safe_csv_cell(ticket.ticket_code if ticket else ''),
                _safe_csv_cell(ticket.status if ticket else ''),
                _safe_csv_cell(len(members)),
                _safe_csv_cell(leader_member.full_name if leader_member else b.leader.full_name),
                _safe_csv_cell(leader_member.email if leader_member else b.leader.email),
                _safe_csv_cell(leader_member.phone if leader_member else b.leader.phone),
                _safe_csv_cell(leader_member.college if leader_member else ''),
                _safe_csv_cell(roster),
                _safe_csv_cell(b.created_at.isoformat()),
            ])
            writer.writerow(row)

        return response


def _build_booking_gateway_status(
    *,
    payments: list[Payment],
    webhook_events: list[WebhookEvent],
    financial_events: list[FinancialEvent],
) -> str:
    wh_types = {w.event_type for w in webhook_events}
    if any(p.status == Payment.Status.CAPTURED for p in payments) or 'payment.captured' in wh_types or 'order.paid' in wh_types:
        if any(p.status == Payment.Status.CAPTURED for p in payments):
            return 'CAPTURED'
        return 'CAPTURED_AT_GATEWAY (webhook observed)'
    if any(p.status == Payment.Status.AUTHORIZED for p in payments) or 'payment.authorized' in wh_types:
        return 'AUTHORIZED_UNCAPTURED'
    if any(fe.event_type.startswith('refund.') for fe in financial_events):
        return 'GATEWAY_REFUND_EVENT_RECORDED'
    if any(p.status == Payment.Status.FAILED for p in payments) or 'payment.failed' in wh_types:
        return 'FAILED'
    if any(p.razorpay_order_id for p in payments):
        return 'ORDER_CREATED_UNPAID'
    return 'NO_GATEWAY_ORDER'


def _build_manual_review_reason(
    *,
    booking: Booking,
    payments: list[Payment],
    audit_logs: list[AuditLog],
    can_view_finance_telemetry: bool,
) -> str:
    if booking.status != Booking.Status.MANUAL_REVIEW_REQUIRED:
        return ''
    if not can_view_finance_telemetry:
        return (
            'Flagged in MANUAL_REVIEW_REQUIRED requiring Finance Admin review. '
            'Detailed gateway and payment telemetry is restricted.'
        )
    for log in audit_logs:
        if any(
            kw in log.action
            for kw in ('MANUAL_REVIEW', 'CAPACITY_CONFLICT', 'STALE_GENERATION', 'LEGACY')
        ) and log.reason:
            return sanitize_log_text(log.reason)
    for p in payments:
        if p.failure_reason:
            return sanitize_log_text(p.failure_reason)
    return (
        'Flagged in MANUAL_REVIEW_REQUIRED (e.g., stale/failed payment capture conflict, '
        'capacity conflict, or legacy status migration) requiring organizer review against Razorpay.'
    )


FINANCE_REDACTED_AUDIT_ACTIONS = frozenset({
    'BOOKING_INVESTIGATION_NOTE',
    'FINANCIAL_EVENT_ACKNOWLEDGED',
    'STALE_GENERATION_PAYMENT_CAPTURED_MANUAL_REVIEW',
})

_RAZORPAY_ID_RE = re.compile(r'\b(?:order|pay|rfnd|disp|evt)_[A-Za-z0-9_-]{4,}\b')

_COORDINATOR_SENSITIVE_METADATA_KEYS = frozenset({
    'razorpay_order_id',
    'razorpay_payment_id',
    'razorpay_signature',
    'razorpay_refund_id',
    'razorpay_event_id',
    'payment_id',
    'order_id',
    'refund_id',
    'dispute_id',
    'gateway_entity_id',
    'external_event_id',
    'payload',
    'raw_payload',
    'raw_metadata',
    'gateway_payload',
    'webhook_payload',
    'webhook_event_id',
    'failure_reason',
    'provider_message_id',
    'recipient_email',
    'last_error',
    'idempotency_key',
    'signature',
    'payment_method',
    'method',
    'amount_paise',
    'fee_paise',
})

_COORDINATOR_SENSITIVE_METADATA_TOKENS = (
    'razorpay',
    'order_id',
    'payment_id',
    'refund',
    'dispute',
    'gateway',
    'payload',
    'webhook',
    'signature',
    'provider_message',
    'idempotency',
    'failure_reason',
)


def _sanitize_coordinator_text(text: str) -> str:
    cleaned = sanitize_log_text(text or '')
    return _RAZORPAY_ID_RE.sub('[REDACTED_GATEWAY_ID]', cleaned)


def _is_coordinator_sensitive_key(key: object) -> bool:
    normalized = str(key).strip().lower()
    if normalized in _COORDINATOR_SENSITIVE_METADATA_KEYS:
        return True
    return any(tok in normalized for tok in _COORDINATOR_SENSITIVE_METADATA_TOKENS)


def _redact_coordinator_audit_metadata(value: object) -> object:
    """Recursively remove payment/gateway identifiers from AuditLog metadata for coordinator views."""
    if isinstance(value, dict):
        sanitized: dict[str, object] = {}
        for k, v in value.items():
            if _is_coordinator_sensitive_key(k):
                continue
            sanitized[str(k)] = _redact_coordinator_audit_metadata(v)
        return sanitized
    if isinstance(value, list):
        return [_redact_coordinator_audit_metadata(item) for item in value]
    if isinstance(value, tuple):
        return [_redact_coordinator_audit_metadata(item) for item in value]
    if isinstance(value, str):
        return _sanitize_coordinator_text(value)
    return value


class AdminBookingInvestigationView(APIView):
    """
    Read-only booking investigation dossier uniting booking, members, payments, attempts,
    webhooks, financial events, ticket, check-in logs, outbox emails, reconciliation, audit logs,
    and an authoritative chronological timeline strictly from real database records.
    """

    permission_classes = [IsAnyOperationsAdmin]

    def get(self, request, id):
        booking = get_object_or_404(
            annotate_booking_payment_flags(
                Booking.objects.select_related('event', 'leader', 'ticket', 'ticket__checked_in_by')
                .prefetch_related('members', 'event__assigned_coordinators')
            ),
            pk=id,
        )
        coordinator_only = is_coordinator_only(request.user)
        if coordinator_only and not booking.event.assigned_coordinators.filter(pk=request.user.pk).exists():
            raise PermissionDenied('You do not have access to bookings for this event.')

        can_view_finance_telemetry = not coordinator_only and bool(
            request.user.is_superuser
            or request.user.is_staff
            or getattr(request.user, 'role', '') in {'SUPER_ADMIN', 'FINANCE_ADMIN', 'TECH_ADMIN'}
        )

        payments = list(booking.payments.order_by('created_at')) if can_view_finance_telemetry else []
        ticket = getattr(booking, 'ticket', None)
        checkin_logs = (
            list(
                CheckInLog.objects.filter(ticket=ticket)
                .select_related('scanner', 'event_filter')
                .order_by('created_at')
            )
            if ticket is not None
            else []
        )
        outbox_items = (
            list(EmailOutbox.objects.filter(booking=booking).order_by('created_at'))
            if can_view_finance_telemetry
            else []
        )

        attempts = (
            list(booking.order_attempts.order_by('created_at'))
            if can_view_finance_telemetry
            else []
        )
        financial_events = (
            list(FinancialEvent.objects.filter(booking=booking).order_by('created_at'))
            if can_view_finance_telemetry
            else []
        )

        webhook_events: list[WebhookEvent] = []
        if can_view_finance_telemetry:
            order_ids = {p.razorpay_order_id for p in payments if p.razorpay_order_id}
            order_ids.update(a.razorpay_order_id for a in attempts if a.razorpay_order_id)
            payment_ids = {p.razorpay_payment_id for p in payments if p.razorpay_payment_id}
            wh_q = Q(financial_event__booking=booking)
            wh_tokens = list(order_ids | payment_ids | {str(booking.id), booking.booking_ref})
            wh_qs = WebhookEvent.objects.annotate(payload_txt=Cast('payload', TextField()))
            token_q = Q()
            for tok in wh_tokens:
                if tok:
                    token_q |= Q(payload_txt__contains=tok)
            webhook_events = list(wh_qs.filter(wh_q | token_q).distinct().order_by('received_at')[:50])

        target_ids = [str(booking.id)]
        if ticket is not None:
            target_ids.append(str(ticket.id))
        if can_view_finance_telemetry:
            target_ids.extend(str(p.id) for p in payments)
            target_ids.extend(str(fe.id) for fe in financial_events)
            target_ids.extend(str(a.id) for a in attempts)

        audit_qs = AuditLog.objects.select_related('actor').filter(
            Q(target_id__in=target_ids)
            | Q(metadata__booking_ref=booking.booking_ref)
            | Q(metadata__booking_id=str(booking.id))
        )
        if not can_view_finance_telemetry:
            audit_qs = audit_qs.exclude(action__in=FINANCE_REDACTED_AUDIT_ACTIONS).exclude(
                Q(action__icontains='PAYMENT')
                | Q(action__icontains='FINANCIAL')
                | Q(action__icontains='RECONCIL')
                | Q(action__icontains='WEBHOOK')
                | Q(action__icontains='MANUAL_REVIEW')
                | Q(
                    target_type__in=[
                        'Payment',
                        'FinancialEvent',
                        'PaymentOrderAttempt',
                        'WebhookEvent',
                        'EmailOutbox',
                    ]
                )
            )
        audit_logs = list(audit_qs.distinct().order_by('created_at')[:100])

        reconcile_runs = (
            list(
                ReconciliationRun.objects.filter(started_at__gte=booking.created_at)
                .exclude(status=ReconciliationRun.Status.SKIPPED_OVERLAP)
                .order_by('-started_at')[:10]
            )
            if can_view_finance_telemetry
            else []
        )

        latest_payment = payments[-1] if payments else None
        captured_or_active_payment = next(
            (p for p in reversed(payments) if p.status == Payment.Status.CAPTURED),
            latest_payment,
        )
        statuses = {
            'gateway_status': (
                _build_booking_gateway_status(
                    payments=payments,
                    webhook_events=webhook_events,
                    financial_events=financial_events,
                )
                if can_view_finance_telemetry
                else 'RESTRICTED'
            ),
            'application_payment_status': (
                (captured_or_active_payment.status if captured_or_active_payment else 'NONE')
                if can_view_finance_telemetry
                else 'RESTRICTED'
            ),
            'booking_status': booking.status,
            'ticket_status': ticket.status if ticket is not None else 'NOT_ISSUED',
        }

        timeline: list[dict[str, object]] = []
        timeline.append(
            {
                'timestamp': booking.created_at.isoformat(),
                'category': 'BOOKING',
                'title': f'Booking created ({booking.booking_ref})',
                'detail': f'{booking.booking_type} · ₹{booking.amount_rupees} · hold generation #{booking.reservation_generation}',
                'severity': 'INFORMATIONAL',
            }
        )
        for att in attempts:
            timeline.append(
                {
                    'timestamp': att.created_at.isoformat(),
                    'category': 'ORDER_ATTEMPT',
                    'title': f'Order attempt {att.status} (gen #{att.reservation_generation})',
                    'detail': ' · '.join(
                        part
                        for part in [
                            att.idempotency_key,
                            att.razorpay_order_id or '',
                            att.last_error_classification or sanitize_log_text(att.error_message or ''),
                        ]
                        if part
                    ),
                    'severity': 'CRITICAL' if att.status == PaymentOrderAttempt.Status.AMBIGUOUS else 'INFORMATIONAL',
                }
            )
        for pay in payments:
            timeline.append(
                {
                    'timestamp': pay.created_at.isoformat(),
                    'category': 'PAYMENT',
                    'title': f'Payment record {pay.status} ({pay.razorpay_order_id})',
                    'detail': ' · '.join(
                        part
                        for part in [
                            pay.razorpay_payment_id or 'no gateway payment ID yet',
                            f'gen #{pay.reservation_generation}',
                            pay.method or '',
                            sanitize_log_text(pay.failure_reason or ''),
                        ]
                        if part
                    ),
                    'severity': (
                        'CRITICAL'
                        if pay.status == Payment.Status.MANUAL_REVIEW
                        else 'WARNING'
                        if pay.status == Payment.Status.FAILED
                        else 'INFORMATIONAL'
                    ),
                }
            )
            if pay.verified_at:
                timeline.append(
                    {
                        'timestamp': pay.verified_at.isoformat(),
                        'category': 'PAYMENT',
                        'title': f'Payment verified/settled ({pay.status})',
                        'detail': f'{pay.razorpay_payment_id or pay.razorpay_order_id}',
                        'severity': 'INFORMATIONAL',
                    }
                )
        for wh in webhook_events:
            timeline.append(
                {
                    'timestamp': wh.received_at.isoformat(),
                    'category': 'WEBHOOK',
                    'title': f'Webhook {wh.event_type} ({wh.event_id})',
                    'detail': (
                        f'Processed cleanly at {wh.processed_at.isoformat()}'
                        if wh.processed and wh.processed_at
                        else f'Error: {sanitize_log_text(wh.processing_error)}'
                        if wh.processing_error
                        else 'Unprocessed'
                    ),
                    'severity': (
                        'CRITICAL'
                        if (not wh.processed or wh.processing_error)
                        else 'WARNING'
                        if wh.event_type == 'payment.failed'
                        else 'INFORMATIONAL'
                    ),
                }
            )
        for fe in financial_events:
            timeline.append(
                {
                    'timestamp': fe.created_at.isoformat(),
                    'category': 'FINANCIAL_EVENT',
                    'title': f'Financial event {fe.event_type} ({fe.resolution_status})',
                    'detail': sanitize_log_text(fe.summary),
                    'severity': 'CRITICAL' if fe.resolution_status == FinancialEvent.ResolutionStatus.UNRESOLVED else 'WARNING',
                }
            )
        if ticket is not None:
            timeline.append(
                {
                    'timestamp': ticket.issued_at.isoformat(),
                    'category': 'TICKET',
                    'title': f'QR ticket issued ({ticket.ticket_code})',
                    'detail': f'Status: {ticket.status}',
                    'severity': 'INFORMATIONAL',
                }
            )
        for cl in checkin_logs:
            timeline.append(
                {
                    'timestamp': cl.created_at.isoformat(),
                    'category': 'CHECKIN',
                    'title': f'Gate scan: {cl.outcome}',
                    'detail': f'{cl.scanner.email if cl.scanner else "Unknown"} · {cl.details}',
                    'severity': 'INFORMATIONAL' if cl.outcome == CheckInLog.Outcome.ADMITTED else 'WARNING',
                }
            )
        for ob in outbox_items:
            timeline.append(
                {
                    'timestamp': (ob.sent_at or ob.created_at).isoformat(),
                    'category': 'EMAIL',
                    'title': f'Email {ob.template_key}: {ob.status}',
                    'detail': sanitize_log_text(ob.last_error) if ob.last_error else ob.provider_message_id or f'Attempts: {ob.attempts}',
                    'severity': 'WARNING' if ob.status == EmailOutbox.Status.FAILED else 'INFORMATIONAL',
                }
            )
        for log in audit_logs:
            reason_txt = (
                sanitize_log_text(log.reason or '')
                if can_view_finance_telemetry
                else _sanitize_coordinator_text(log.reason or '')
            )
            timeline.append(
                {
                    'timestamp': log.created_at.isoformat(),
                    'category': 'AUDIT',
                    'title': log.action,
                    'detail': f'{log.actor.email if log.actor else "System"}{" · " + reason_txt if reason_txt else ""}',
                    'severity': (
                        'CRITICAL'
                        if 'MANUAL_REVIEW' in log.action or 'CONFLICT' in log.action
                        else 'INFORMATIONAL'
                    ),
                }
            )

        timeline.sort(key=lambda item: str(item['timestamp']))

        return Response(
            {
                'booking': {
                    **AdminBookingSerializer(booking, context={'request': request}).data,
                    'reservation_generation': booking.reservation_generation,
                    'updated_at': booking.updated_at.isoformat(),
                    'leader_email': booking.leader.email,
                },
                'statuses': statuses,
                'manual_review_reason': _build_manual_review_reason(
                    booking=booking,
                    payments=payments,
                    audit_logs=audit_logs,
                    can_view_finance_telemetry=can_view_finance_telemetry,
                ),
                'gateway_telemetry_restricted': not can_view_finance_telemetry,
                'payments': [
                    {
                        'id': str(p.id),
                        'razorpay_order_id': p.razorpay_order_id,
                        'razorpay_payment_id': p.razorpay_payment_id or '',
                        'amount_paise': p.amount_paise,
                        'amount_rupees': p.amount_rupees,
                        'currency': p.currency,
                        'status': p.status,
                        'reservation_generation': p.reservation_generation,
                        'method': p.method,
                        'failure_reason': sanitize_log_text(p.failure_reason or ''),
                        'verified_at': p.verified_at.isoformat() if p.verified_at else None,
                        'created_at': p.created_at.isoformat(),
                    }
                    for p in payments
                ],
                'order_attempts': AdminPaymentOrderAttemptSerializer(attempts, many=True).data,
                'webhook_events': [
                    {
                        'id': w.id,
                        'event_id': w.event_id,
                        'event_type': w.event_type,
                        'processed': w.processed,
                        'processing_error': sanitize_log_text(w.processing_error or ''),
                        'received_at': w.received_at.isoformat() if w.received_at else None,
                        'processed_at': w.processed_at.isoformat() if w.processed_at else None,
                    }
                    for w in webhook_events
                ],
                'financial_events': AdminFinancialEventSerializer(financial_events, many=True).data,
                'checkin_logs': [
                    {
                        'id': cl.id,
                        'scanned_ref': cl.scanned_ref,
                        'outcome': cl.outcome,
                        'details': cl.details,
                        'scanner_email': cl.scanner.email if cl.scanner else None,
                        'event_name': cl.event_filter.official_name if cl.event_filter else booking.event.official_name,
                        'created_at': cl.created_at.isoformat(),
                    }
                    for cl in checkin_logs
                ],
                'email_outbox': [
                    {
                        'id': str(ob.id),
                        'recipient_email': ob.recipient_email,
                        'subject': ob.subject,
                        'template_key': ob.template_key,
                        'dedupe_key': ob.dedupe_key,
                        'booking_ref': booking.booking_ref,
                        'status': ob.status,
                        'attempts': ob.attempts,
                        'max_attempts': ob.max_attempts,
                        'last_error': sanitize_log_text(ob.last_error or ''),
                        'provider_message_id': ob.provider_message_id,
                        'sent_at': ob.sent_at.isoformat() if ob.sent_at else None,
                        'created_at': ob.created_at.isoformat(),
                    }
                    for ob in outbox_items
                ],
                'reconciliation_runs': [serialize_reconciliation_run(r) for r in reconcile_runs],
                'audit_logs': [
                    {
                        'id': log.id,
                        'actor_email': log.actor.email if log.actor else '',
                        'action': log.action,
                        'target_type': log.target_type,
                        'target_id': log.target_id,
                        'reason': (
                            sanitize_log_text(log.reason or '')
                            if can_view_finance_telemetry
                            else _sanitize_coordinator_text(log.reason or '')
                        ),
                        'metadata': (
                            log.metadata
                            if can_view_finance_telemetry
                            else _redact_coordinator_audit_metadata(log.metadata)
                        ),
                        'created_at': log.created_at.isoformat(),
                    }
                    for log in audit_logs
                ],
                'timeline': timeline,
                'resolution_support': {
                    'in_app_resolution_supported': False,
                    'supported_actions': (
                        ['record_investigation_note'] if can_view_finance_telemetry else []
                    ),
                    'note': (
                        'Read-only investigation workflow: MANUAL_REVIEW_REQUIRED bookings are never '
                        'auto-confirmed, ticketed, cancelled, or refunded automatically. In-app resolution '
                        'would require an explicit audited review-decision model and gateway re-verification.'
                    ),
                },
            },
            status=status.HTTP_200_OK,
        )


class AdminBookingInvestigationNoteView(APIView):
    """
    Append an audited organizer investigation note to a booking without mutating Booking.status
    or dismissing active escalation alerts.
    """

    permission_classes = [IsFinanceAdmin]
    throttle_classes = [ResilientScopedRateThrottle]
    throttle_scope = 'admin_write'

    def post(self, request, id):
        booking = get_object_or_404(Booking, pk=id)
        note = str((request.data or {}).get('note') or '').strip()
        if not note:
            return Response(
                {'detail': 'Provide an investigation note before submitting.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        note = note[:255]
        log = log_audit_event(
            actor=request.user,
            action='BOOKING_INVESTIGATION_NOTE',
            target_type='Booking',
            target_id=str(booking.id),
            reason=note,
            metadata={
                'booking_ref': booking.booking_ref,
                'booking_status': booking.status,
            },
        )
        return Response(
            {
                'id': log.id,
                'actor_email': request.user.email,
                'action': log.action,
                'target_type': log.target_type,
                'target_id': log.target_id,
                'reason': log.reason,
                'metadata': log.metadata,
                'created_at': log.created_at.isoformat(),
            },
            status=status.HTTP_201_CREATED,
        )
