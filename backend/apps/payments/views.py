import hmac
from django.conf import settings
from django.db import DatabaseError, transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.audit.services import log_audit_event
from apps.bookings.models import Booking
from apps.bookings.serializers import BookingSerializer
from apps.bookings.services import BookingConflictError
from common.observability import sanitize_log_text
from common.permissions import (
    IsAnyOperationsAdmin,
    IsFinanceAdmin,
    get_coordinator_event_ids,
    is_coordinator_only,
)
from common.throttling import ResilientScopedRateThrottle

from .alerts import run_ops_alert_check
from .gateway import GatewayConfigurationError, GatewayRequestError
from .models import FinancialEvent, Payment, PaymentOrderAttempt, ReconciliationRun, WebhookEvent
from .ops import (
    build_advisory_operational_warnings,
    build_payment_ops_telemetry,
    serialize_reconciliation_run,
)
from .serializers import (
    AdminFinancialEventSerializer,
    AdminPaymentOrderAttemptSerializer,
    CreatePaymentOrderSerializer,
    FreeBookingConfirmSerializer,
    ReconcilePaymentsSerializer,
    VerifyPaymentSerializer,
)
from .services import (
    PaymentVerificationError,
    confirm_free_booking,
    create_order_for_booking,
    get_finance_summary,
    handle_razorpay_webhook,
    reconcile_pending_payments,
    verify_and_confirm_checkout_payment,
)


class CreatePaymentOrderView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [ResilientScopedRateThrottle]
    throttle_scope = 'payment_action'

    def post(self, request):
        serializer = CreatePaymentOrderSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            order_payload = create_order_for_booking(
                booking_id=serializer.validated_data['booking_id'],
                user=request.user,
            )
        except BookingConflictError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        except GatewayConfigurationError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        except GatewayRequestError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_502_BAD_GATEWAY)

        return Response(order_payload, status=status.HTTP_200_OK)


class VerifyPaymentView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [ResilientScopedRateThrottle]
    throttle_scope = 'payment_action'

    def post(self, request):
        serializer = VerifyPaymentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            booking, _ = verify_and_confirm_checkout_payment(
                user=request.user,
                razorpay_order_id=serializer.validated_data['razorpay_order_id'],
                razorpay_payment_id=serializer.validated_data['razorpay_payment_id'],
                razorpay_signature=serializer.validated_data['razorpay_signature'],
            )
        except PaymentVerificationError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except GatewayConfigurationError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        refreshed = (
            Booking.objects.select_related('event', 'ticket')
            .prefetch_related('members', 'payments', 'order_attempts', 'event__assigned_coordinators')
            .get(pk=booking.pk)
        )
        data = BookingSerializer(refreshed, context={'request': request}).data
        if refreshed.status == Booking.Status.MANUAL_REVIEW_REQUIRED:
            return Response(
                {
                    'detail': (
                        'Capacity filled before confirmation completed. '
                        'Your payment is recorded for organizer manual review.'
                    ),
                    'booking': data,
                },
                status=status.HTTP_409_CONFLICT,
            )
        return Response({'booking': data}, status=status.HTTP_200_OK)


class FreeBookingConfirmView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [ResilientScopedRateThrottle]
    throttle_scope = 'payment_action'

    def post(self, request):
        serializer = FreeBookingConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            booking = confirm_free_booking(
                booking_id=serializer.validated_data['booking_id'],
                user=request.user,
            )
        except BookingConflictError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)

        refreshed = (
            Booking.objects.select_related('event', 'ticket')
            .prefetch_related('members', 'payments', 'order_attempts', 'event__assigned_coordinators')
            .get(pk=booking.pk)
        )
        return Response({'booking': BookingSerializer(refreshed, context={'request': request}).data})


@method_decorator(csrf_exempt, name='dispatch')
class RazorpayWebhookView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        signature = request.headers.get('X-Razorpay-Signature', '')
        header_event_id = request.headers.get('X-Razorpay-Event-Id')

        try:
            result = handle_razorpay_webhook(
                raw_body=request.body,
                signature=signature,
                header_event_id=header_event_id,
            )
        except PaymentVerificationError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except GatewayConfigurationError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        return Response(result, status=status.HTTP_200_OK)


class AdminReconcilePaymentsView(APIView):
    permission_classes = [IsFinanceAdmin]
    throttle_classes = [ResilientScopedRateThrottle]
    throttle_scope = 'admin_write'

    def post(self, request):
        serializer = ReconcilePaymentsSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        try:
            stats = reconcile_pending_payments(
                older_than_minutes=serializer.validated_data['older_than_minutes'],
                deadline_seconds=20.0,
                trigger=ReconciliationRun.Trigger.ADMIN,
            )
        except GatewayConfigurationError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response(stats, status=status.HTTP_200_OK)


class AdminFinanceSummaryView(APIView):
    permission_classes = [IsAnyOperationsAdmin]

    def get(self, request):
        scoped_ids = (
            get_coordinator_event_ids(request.user)
            if is_coordinator_only(request.user)
            else None
        )
        return Response(get_finance_summary(scoped_event_ids=scoped_ids), status=status.HTTP_200_OK)


@method_decorator(csrf_exempt, name='dispatch')
class InternalReconcilePaymentsView(APIView):
    """Secret-authenticated POST endpoint for scheduled gateway payment & hold reconciliation."""

    authentication_classes = []
    permission_classes = [AllowAny]
    http_method_names = ['post']

    def post(self, request):
        expected_secret = (getattr(settings, 'INTERNAL_CRON_SECRET', '') or '').strip()
        if not expected_secret or 'replace_with' in expected_secret.lower():
            return Response(
                {'detail': 'Internal reconciliation secret is not configured.'},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        provided_secret = (request.headers.get('X-Cron-Secret') or '').strip()
        if not provided_secret or not hmac.compare_digest(provided_secret, expected_secret):
            return Response({'detail': 'Invalid cron secret.'}, status=status.HTTP_403_FORBIDDEN)

        try:
            stats = reconcile_pending_payments(
                older_than_minutes=0,
                max_bookings=20,
                deadline_seconds=18.0,
                trigger=ReconciliationRun.Trigger.SCHEDULED,
            )
        except GatewayConfigurationError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        except DatabaseError:
            return Response(
                {'status': 'db_unavailable', 'detail': 'Database unavailable during scheduled reconciliation.'},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        return Response(stats, status=status.HTTP_200_OK)


class AdminPaymentOrderAttemptListView(APIView):
    """Authorized financial/technical admin inspection view for ambiguous/failed order attempts."""

    permission_classes = [IsFinanceAdmin]

    def get(self, request):
        qs = PaymentOrderAttempt.objects.select_related('booking', 'booking__event').all()
        status_filter = (request.query_params.get('status') or '').strip().upper()
        booking_ref = (request.query_params.get('booking_ref') or '').strip()

        if status_filter:
            qs = qs.filter(status=status_filter)
        if booking_ref:
            qs = qs.filter(booking__booking_ref__icontains=booking_ref)

        try:
            page = max(1, int(request.query_params.get('page', 1)))
        except (TypeError, ValueError):
            page = 1
        try:
            page_size = min(100, max(1, int(request.query_params.get('page_size', 25))))
        except (TypeError, ValueError):
            page_size = 25

        total = qs.count()
        offset = (page - 1) * page_size
        items = list(qs[offset : offset + page_size])
        return Response(
            {
                'count': total,
                'page': page,
                'page_size': page_size,
                'results': AdminPaymentOrderAttemptSerializer(items, many=True).data,
            },
            status=status.HTTP_200_OK,
        )


class AdminFinancialEventListView(APIView):
    """Authorized financial/technical admin inspection view for gateway refunds, disputes & unresolved events."""

    permission_classes = [IsFinanceAdmin]

    def get(self, request):
        qs = FinancialEvent.objects.select_related('booking', 'payment').all()
        resolution_filter = (request.query_params.get('resolution_status') or '').strip().upper()
        event_type_filter = (request.query_params.get('event_type') or '').strip()
        booking_ref = (request.query_params.get('booking_ref') or '').strip()

        if resolution_filter:
            qs = qs.filter(resolution_status=resolution_filter)
        if event_type_filter:
            qs = qs.filter(event_type__istartswith=event_type_filter)
        if booking_ref:
            qs = qs.filter(booking__booking_ref__icontains=booking_ref)

        try:
            page = max(1, int(request.query_params.get('page', 1)))
        except (TypeError, ValueError):
            page = 1
        try:
            page_size = min(100, max(1, int(request.query_params.get('page_size', 25))))
        except (TypeError, ValueError):
            page_size = 25

        total = qs.count()
        offset = (page - 1) * page_size
        items = list(qs[offset : offset + page_size])
        return Response(
            {
                'count': total,
                'page': page,
                'page_size': page_size,
                'results': AdminFinancialEventSerializer(items, many=True).data,
            },
            status=status.HTTP_200_OK,
        )


class AdminPaymentHealthView(APIView):
    """PII-free Payment Ops & Health telemetry and alert thresholds for Admin/Finance/Tech roles."""

    permission_classes = [IsFinanceAdmin]

    def get(self, request):
        now = timezone.now()
        include_user_warnings = bool(
            request.user.is_superuser
            or getattr(request.user, 'role', '') in {'SUPER_ADMIN', 'TECH_ADMIN'}
        )
        return Response(
            {
                'timestamp': now.isoformat(),
                **build_payment_ops_telemetry(now=now),
                'advisory_warnings': build_advisory_operational_warnings(
                    now=now,
                    include_user_warnings=include_user_warnings,
                ),
            },
            status=status.HTTP_200_OK,
        )


class AdminFinancialEventAcknowledgeView(APIView):
    """Audited read-only review acknowledgement for UNRESOLVED gateway FinancialEvent records."""

    permission_classes = [IsFinanceAdmin]
    throttle_classes = [ResilientScopedRateThrottle]
    throttle_scope = 'admin_write'

    def post(self, request, event_id):
        reason = str((request.data or {}).get('reason') or '').strip()
        if not reason:
            return Response(
                {'detail': 'Provide an investigation reason before acknowledging this financial event.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        reason = reason[:255]

        with transaction.atomic():
            fin_event = get_object_or_404(
                FinancialEvent.objects.select_for_update(of=('self',)).select_related('booking'),
                pk=event_id,
            )
            if fin_event.resolution_status != FinancialEvent.ResolutionStatus.UNRESOLVED:
                return Response(
                    {'detail': f'Financial event is already {fin_event.resolution_status}.'},
                    status=status.HTTP_409_CONFLICT,
                )
            fin_event.resolution_status = FinancialEvent.ResolutionStatus.ACKNOWLEDGED
            fin_event.save(update_fields=['resolution_status', 'updated_at'])

            log_audit_event(
                actor=request.user,
                action='FINANCIAL_EVENT_ACKNOWLEDGED',
                target_type='FinancialEvent',
                target_id=str(fin_event.id),
                reason=reason,
                metadata={
                    'event_type': fin_event.event_type,
                    'external_event_id': fin_event.external_event_id,
                    'booking_ref': fin_event.booking.booking_ref if fin_event.booking_id else '',
                },
            )

        return Response(
            AdminFinancialEventSerializer(fin_event).data,
            status=status.HTTP_200_OK,
        )


class AdminAuthorizedPaymentListView(APIView):
    """
    Read-only inspector for AUTHORIZED uncaptured payments requiring capture-window review
    in Razorpay Dashboard (window varies by payment method and merchant configuration).
    """

    permission_classes = [IsFinanceAdmin]

    def get(self, request):
        now = timezone.now()
        items = list(
            Payment.objects.filter(status=Payment.Status.AUTHORIZED)
            .select_related('booking', 'booking__event')
            .order_by('created_at')[:50]
        )
        results = []
        for p in items:
            age_hours = round(max(0.0, (now - p.created_at).total_seconds() / 3600.0), 2)
            # Retained for backward API compatibility only; UI displays conservative capture-window copy.
            hours_until_72h = round(max(0.0, 72.0 - age_hours), 2)
            results.append(
                {
                    'id': str(p.id),
                    'booking_id': str(p.booking_id),
                    'booking_ref': p.booking.booking_ref,
                    'booking_status': p.booking.status,
                    'event_slug': p.booking.event.slug,
                    'event_official_name': p.booking.event.official_name,
                    'razorpay_order_id': p.razorpay_order_id,
                    'razorpay_payment_id': p.razorpay_payment_id or '',
                    'amount_paise': p.amount_paise,
                    'amount_rupees': p.amount_rupees,
                    'currency': p.currency,
                    'reservation_generation': p.reservation_generation,
                    'booking_generation': p.booking.reservation_generation,
                    'created_at': p.created_at.isoformat(),
                    'age_hours': age_hours,
                    'hours_until_72h_refund': hours_until_72h,
                    'over_12h': age_hours >= 12.0,
                    'needs_capture_review': age_hours >= 12.0,
                    'extended_age_48h': age_hours >= 48.0,
                    'approaching_72h_refund': age_hours >= 48.0,
                }
            )
        return Response({'count': len(results), 'results': results}, status=status.HTTP_200_OK)


class AdminFailedWebhookListView(APIView):
    """PII-free, signature-free paginated view of failed or errored Razorpay webhook deliveries."""

    permission_classes = [IsFinanceAdmin]

    def get(self, request):
        state = (request.query_params.get('state') or 'all').strip().lower()
        qs = WebhookEvent.objects.filter(Q(processed=False) | ~Q(processing_error='')).select_related('reviewed_by')
        if state == 'active':
            qs = qs.filter(Q(processed=False) | (~Q(processing_error='') & Q(reviewed_at__isnull=True)))
        elif state == 'reviewed':
            qs = qs.filter(reviewed_at__isnull=False)
        qs = qs.order_by('-received_at')

        try:
            page = max(1, int(request.query_params.get('page', 1)))
        except (TypeError, ValueError):
            page = 1
        try:
            page_size = min(100, max(1, int(request.query_params.get('page_size', 25))))
        except (TypeError, ValueError):
            page_size = 25

        total = qs.count()
        offset = (page - 1) * page_size
        items = list(qs[offset : offset + page_size])
        results = [
            {
                'id': item.id,
                'event_id': item.event_id,
                'event_type': item.event_type,
                'processed': item.processed,
                'processing_error': sanitize_log_text(item.processing_error or ''),
                'received_at': item.received_at.isoformat() if item.received_at else None,
                'processed_at': item.processed_at.isoformat() if item.processed_at else None,
                'reviewed_at': item.reviewed_at.isoformat() if item.reviewed_at else None,
                'reviewed_by_email': item.reviewed_by.email if item.reviewed_by_id else None,
                'review_note': sanitize_log_text(item.review_note or ''),
            }
            for item in items
        ]
        return Response(
            {
                'count': total,
                'page': page,
                'page_size': page_size,
                'results': results,
            },
            status=status.HTTP_200_OK,
        )


class AdminWebhookAcknowledgeView(APIView):
    """
    Audited review marker for handled (processed=True) webhooks that recorded a processing_error.
    Preserves the original webhook row and error verbatim. Never retries or reprocesses webhooks.
    Genuinely unprocessed (processed=False) webhooks cannot be dismissed via review acknowledgement.
    """

    permission_classes = [IsFinanceAdmin]
    throttle_classes = [ResilientScopedRateThrottle]
    throttle_scope = 'admin_write'

    def post(self, request, webhook_id):
        reason = str((request.data or {}).get('reason') or '').strip()
        if not reason:
            return Response(
                {'detail': 'Provide an investigation reason before marking this webhook error reviewed.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        reason = reason[:255]

        with transaction.atomic():
            wh = get_object_or_404(
                WebhookEvent.objects.select_for_update(of=('self',)),
                pk=webhook_id,
            )
            if not wh.processed:
                return Response(
                    {'detail': 'Unprocessed webhooks cannot be dismissed as reviewed.'},
                    status=status.HTTP_409_CONFLICT,
                )
            if not (wh.processing_error or '').strip():
                return Response(
                    {'detail': 'This webhook has no recorded processing error.'},
                    status=status.HTTP_409_CONFLICT,
                )
            if wh.reviewed_at is not None:
                return Response(
                    {'detail': 'This webhook error has already been marked reviewed.'},
                    status=status.HTTP_409_CONFLICT,
                )

            wh.reviewed_at = timezone.now()
            wh.reviewed_by = request.user
            wh.review_note = reason
            wh.save(update_fields=['reviewed_at', 'reviewed_by', 'review_note'])

            log_audit_event(
                actor=request.user,
                action='WEBHOOK_ERROR_ACKNOWLEDGED',
                target_type='WebhookEvent',
                target_id=str(wh.id),
                reason=reason,
                metadata={
                    'event_id': wh.event_id,
                    'event_type': wh.event_type,
                    'processing_error_summary': sanitize_log_text(wh.processing_error)[:180],
                },
            )

        return Response(
            {
                'id': wh.id,
                'event_id': wh.event_id,
                'event_type': wh.event_type,
                'processed': wh.processed,
                'processing_error': sanitize_log_text(wh.processing_error or ''),
                'received_at': wh.received_at.isoformat() if wh.received_at else None,
                'processed_at': wh.processed_at.isoformat() if wh.processed_at else None,
                'reviewed_at': wh.reviewed_at.isoformat() if wh.reviewed_at else None,
                'reviewed_by_email': request.user.email,
                'review_note': sanitize_log_text(wh.review_note or ''),
            },
            status=status.HTTP_200_OK,
        )


class AdminReconciliationRunListView(APIView):
    """Recent paginated reconciliation-run execution history for Finance/Technical/Super Admins."""

    permission_classes = [IsFinanceAdmin]

    def get(self, request):
        qs = ReconciliationRun.objects.order_by('-started_at')
        try:
            page = max(1, int(request.query_params.get('page', 1)))
        except (TypeError, ValueError):
            page = 1
        try:
            page_size = min(100, max(1, int(request.query_params.get('page_size', 25))))
        except (TypeError, ValueError):
            page_size = 25

        total = qs.count()
        offset = (page - 1) * page_size
        runs = list(qs[offset : offset + page_size])
        return Response(
            {
                'count': total,
                'page': page,
                'page_size': page_size,
                'results': [serialize_reconciliation_run(r) for r in runs],
            },
            status=status.HTTP_200_OK,
        )


@method_decorator(csrf_exempt, name='dispatch')
class InternalOpsAlertCheckView(APIView):
    """Secret-authenticated POST endpoint for independent out-of-band ops alert checking."""

    authentication_classes = []
    permission_classes = [AllowAny]
    http_method_names = ['post']

    def post(self, request):
        expected_secret = (getattr(settings, 'INTERNAL_CRON_SECRET', '') or '').strip()
        if not expected_secret or 'replace_with' in expected_secret.lower():
            return Response(
                {'detail': 'Internal ops alert secret is not configured.'},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        provided_secret = (request.headers.get('X-Cron-Secret') or '').strip()
        if not provided_secret or not hmac.compare_digest(provided_secret, expected_secret):
            return Response({'detail': 'Invalid cron secret.'}, status=status.HTTP_403_FORBIDDEN)

        result = run_ops_alert_check()
        return Response(result, status=status.HTTP_200_OK)
