from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.bookings.models import Booking
from apps.bookings.serializers import BookingSerializer
from apps.bookings.services import BookingConflictError
from common.permissions import IsAnyOperationsAdmin, IsFinanceAdmin

from .gateway import GatewayConfigurationError, GatewayRequestError
from .serializers import (
    CreatePaymentOrderSerializer,
    FreeBookingConfirmSerializer,
    ReconcilePaymentsSerializer,
    RefundBookingSerializer,
    VerifyPaymentSerializer,
)
from .services import (
    PaymentVerificationError,
    confirm_free_booking,
    create_order_for_booking,
    get_finance_summary,
    handle_razorpay_webhook,
    issue_booking_refund,
    reconcile_pending_payments,
    verify_and_confirm_checkout_payment,
)


class CreatePaymentOrderView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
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
    throttle_classes = [ScopedRateThrottle]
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
            .prefetch_related('members')
            .get(pk=booking.pk)
        )
        data = BookingSerializer(refreshed, context={'request': request}).data
        if refreshed.status == Booking.Status.REFUND_PENDING:
            return Response(
                {
                    'detail': (
                        'Seats filled before payment confirmation completed. '
                        'Your payment is recorded as REFUND_PENDING for automatic organizer refund.'
                    ),
                    'booking': data,
                },
                status=status.HTTP_409_CONFLICT,
            )
        return Response({'booking': data}, status=status.HTTP_200_OK)


class FreeBookingConfirmView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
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
            .prefetch_related('members')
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
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'admin_write'

    def post(self, request):
        serializer = ReconcilePaymentsSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        try:
            stats = reconcile_pending_payments(
                older_than_minutes=serializer.validated_data['older_than_minutes'],
            )
        except GatewayConfigurationError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response(stats, status=status.HTTP_200_OK)


class AdminFinanceSummaryView(APIView):
    permission_classes = [IsAnyOperationsAdmin]

    def get(self, request):
        return Response(get_finance_summary(), status=status.HTTP_200_OK)


class AdminBookingRefundView(APIView):
    permission_classes = [IsFinanceAdmin]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'admin_write'

    def post(self, request, booking_id):
        serializer = RefundBookingSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            booking = issue_booking_refund(
                booking_id=booking_id,
                actor=request.user,
                reason=serializer.validated_data['reason'],
            )
        except BookingConflictError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        except GatewayConfigurationError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        except GatewayRequestError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_502_BAD_GATEWAY)

        refreshed = (
            Booking.objects.select_related('event', 'ticket')
            .prefetch_related('members')
            .get(pk=booking.pk)
        )
        return Response({'booking': BookingSerializer(refreshed, context={'request': request}).data})