from django.contrib import admin
from .models import (
    FinancialEvent,
    OpsAlertState,
    Payment,
    PaymentOrderAttempt,
    ReconciliationRun,
    WebhookEvent,
)


class _ReadOnlyAuditAdminMixin:
    def has_add_permission(self, request) -> bool:
        return False

    def has_delete_permission(self, request, obj=None) -> bool:
        return False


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


@admin.register(PaymentOrderAttempt)
class PaymentOrderAttemptAdmin(_ReadOnlyAuditAdminMixin, admin.ModelAdmin):
    list_display = (
        'booking_ref',
        'reservation_generation',
        'idempotency_key',
        'status',
        'razorpay_order_id',
        'recovery_attempts',
        'last_error_classification',
        'created_at',
        'updated_at',
    )
    list_filter = ('status', 'currency', 'last_error_classification')
    search_fields = (
        'booking__booking_ref',
        'idempotency_key',
        'razorpay_order_id',
        'last_error_classification',
    )
    readonly_fields = (
        'id',
        'booking_ref',
        'reservation_generation',
        'idempotency_key',
        'amount_paise',
        'currency',
        'status',
        'razorpay_order_id',
        'recovery_attempts',
        'last_error_classification',
        'last_recovery_at',
        'error_message',
        'expires_at',
        'created_at',
        'updated_at',
    )
    exclude = ('booking',)

    @admin.display(description='Booking Ref', ordering='booking__booking_ref')
    def booking_ref(self, obj: PaymentOrderAttempt) -> str:
        return obj.booking.booking_ref


@admin.register(FinancialEvent)
class FinancialEventAdmin(_ReadOnlyAuditAdminMixin, admin.ModelAdmin):
    list_display = (
        'event_type',
        'resolution_status',
        'booking_ref',
        'razorpay_payment_id',
        'razorpay_order_id',
        'gateway_entity_id',
        'amount_paise',
        'created_at',
    )
    list_filter = ('resolution_status', 'event_type', 'currency')
    search_fields = (
        'external_event_id',
        'event_type',
        'gateway_entity_id',
        'razorpay_payment_id',
        'razorpay_order_id',
        'booking__booking_ref',
    )
    readonly_fields = (
        'id',
        'webhook_event',
        'payment',
        'booking_ref',
        'provider',
        'event_type',
        'external_event_id',
        'gateway_entity_id',
        'razorpay_order_id',
        'razorpay_payment_id',
        'amount_paise',
        'currency',
        'resolution_status',
        'payment_status_snapshot',
        'summary',
        'raw_metadata',
        'created_at',
        'updated_at',
    )
    exclude = ('booking',)

    @admin.display(description='Booking Ref', ordering='booking__booking_ref')
    def booking_ref(self, obj: FinancialEvent) -> str:
        return obj.booking.booking_ref if obj.booking_id else '-'


@admin.register(WebhookEvent)
class WebhookEventAdmin(admin.ModelAdmin):
    list_display = ('event_type', 'event_id', 'processed', 'received_at', 'processed_at')
    list_filter = ('event_type', 'processed')
    search_fields = ('event_id', 'event_type')
    readonly_fields = ('provider', 'event_id', 'event_type', 'signature', 'payload', 'received_at', 'processed_at')


@admin.register(ReconciliationRun)
class ReconciliationRunAdmin(_ReadOnlyAuditAdminMixin, admin.ModelAdmin):
    list_display = (
        'started_at',
        'trigger',
        'status',
        'checked_count',
        'confirmed_count',
        'recovered_orders_count',
        'error_count',
        'completed_at',
    )
    list_filter = ('status', 'trigger')
    search_fields = ('id', 'worker_id', 'last_error')
    readonly_fields = (
        'id',
        'trigger',
        'status',
        'worker_id',
        'older_than_minutes',
        'max_bookings',
        'started_at',
        'completed_at',
        'checked_count',
        'confirmed_count',
        'manual_review_count',
        'uncertain_count',
        'expired_count',
        'recovered_orders_count',
        'error_count',
        'error_classifications',
        'last_error',
    )


@admin.register(OpsAlertState)
class OpsAlertStateAdmin(_ReadOnlyAuditAdminMixin, admin.ModelAdmin):
    list_display = (
        'alert_code',
        'is_active',
        'last_severity',
        'last_count',
        'last_delivery_status',
        'last_notified_at',
        'cooldown_until',
        'resolved_at',
    )
    list_filter = ('is_active', 'last_severity', 'last_delivery_status')
    search_fields = ('alert_code', 'last_delivery_error')
    readonly_fields = (
        'alert_code',
        'is_active',
        'last_severity',
        'last_count',
        'last_oldest_age_minutes',
        'first_detected_at',
        'resolved_at',
        'last_notified_at',
        'cooldown_until',
        'last_attempt_at',
        'last_delivery_status',
        'last_delivery_error',
        'delivery_attempts',
        'successful_deliveries',
        'updated_at',
    )
