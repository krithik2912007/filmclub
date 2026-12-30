from rest_framework import serializers
from .models import FinancialEvent, PaymentOrderAttempt


class CreatePaymentOrderSerializer(serializers.Serializer):
    booking_id = serializers.UUIDField()


class VerifyPaymentSerializer(serializers.Serializer):
    razorpay_order_id = serializers.CharField(max_length=64)
    razorpay_payment_id = serializers.CharField(max_length=64)
    razorpay_signature = serializers.CharField(max_length=128)


class FreeBookingConfirmSerializer(serializers.Serializer):
    booking_id = serializers.UUIDField()


class ReconcilePaymentsSerializer(serializers.Serializer):
    older_than_minutes = serializers.IntegerField(min_value=0, max_value=1440, required=False, default=5)


class AdminPaymentOrderAttemptSerializer(serializers.ModelSerializer):
    """PII-free, secret-free Admin serializer for ambiguous and failed order attempts."""

    booking_ref = serializers.CharField(source='booking.booking_ref', read_only=True)
    event_slug = serializers.CharField(source='booking.event.slug', read_only=True)
    event_official_name = serializers.CharField(source='booking.event.official_name', read_only=True)

    class Meta:
        model = PaymentOrderAttempt
        fields = [
            'id',
            'booking_id',
            'booking_ref',
            'event_slug',
            'event_official_name',
            'reservation_generation',
            'idempotency_key',
            'status',
            'razorpay_order_id',
            'amount_paise',
            'currency',
            'recovery_attempts',
            'last_error_classification',
            'error_message',
            'last_recovery_at',
            'expires_at',
            'created_at',
            'updated_at',
        ]


class AdminFinancialEventSerializer(serializers.ModelSerializer):
    """PII-free, secret-free Admin serializer for gateway refund/dispute/lifecycle audit events."""

    booking_ref = serializers.SerializerMethodField()

    class Meta:
        model = FinancialEvent
        fields = [
            'id',
            'external_event_id',
            'event_type',
            'resolution_status',
            'gateway_entity_id',
            'razorpay_order_id',
            'razorpay_payment_id',
            'amount_paise',
            'currency',
            'booking_id',
            'booking_ref',
            'payment_id',
            'payment_status_snapshot',
            'summary',
            'raw_metadata',
            'created_at',
        ]

    def get_booking_ref(self, obj: FinancialEvent) -> str:
        return obj.booking.booking_ref if obj.booking_id else ''