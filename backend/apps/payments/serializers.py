from rest_framework import serializers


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


class RefundBookingSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=255)