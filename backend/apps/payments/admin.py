from django.contrib import admin
from .models import Payment, WebhookEvent


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = (
        'razorpay_order_id',
        'booking',
        'amount_rupees',
        'status',
        'razorpay_payment_id',
        'verified_at',
        'created_at',
    )
    list_filter = ('status', 'provider', 'currency')
    search_fields = ('razorpay_order_id', 'razorpay_payment_id', 'booking__booking_ref')
    readonly_fields = (
        'id',
        'booking',
        'provider',
        'razorpay_order_id',
        'razorpay_payment_id',
        'razorpay_signature',
        'amount_paise',
        'currency',
        'raw_payload',
        'verified_at',
        'created_at',
        'updated_at',
    )


@admin.register(WebhookEvent)
class WebhookEventAdmin(admin.ModelAdmin):
    list_display = ('event_type', 'event_id', 'processed', 'received_at', 'processed_at')
    list_filter = ('event_type', 'processed')
    search_fields = ('event_id', 'event_type')
    readonly_fields = ('provider', 'event_id', 'event_type', 'signature', 'payload', 'received_at', 'processed_at')