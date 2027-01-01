import uuid
from django.conf import settings
from django.db import models
from django.db.models import Q
from apps.bookings.models import Booking


class Payment(models.Model):
    class Provider(models.TextChoices):
        RAZORPAY = 'RAZORPAY', 'Razorpay'

    class Status(models.TextChoices):
        CREATED = 'CREATED', 'Order Created'
        AUTHORIZED = 'AUTHORIZED', 'Authorized'
        CAPTURED = 'CAPTURED', 'Captured'
        FAILED = 'FAILED', 'Failed'
        MANUAL_REVIEW = 'MANUAL_REVIEW', 'Manual Review Required'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    booking = models.ForeignKey(Booking, on_delete=models.PROTECT, related_name='payments')
    provider = models.CharField(
        max_length=24,
        choices=Provider.choices,
        default=Provider.RAZORPAY,
    )
    razorpay_order_id = models.CharField(max_length=64, unique=True)
    razorpay_payment_id = models.CharField(max_length=64, unique=True, null=True, blank=True)
    razorpay_signature = models.CharField(max_length=128, blank=True, default='')
    amount_paise = models.PositiveIntegerField()
    currency = models.CharField(max_length=8, default='INR')
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.CREATED)
    reservation_generation = models.PositiveIntegerField(default=1)
    method = models.CharField(max_length=40, blank=True, default='')
    failure_reason = models.TextField(blank=True, default='')
    raw_payload = models.JSONField(default=dict, blank=True)
    verified_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['booking', 'status']),
            models.Index(fields=['razorpay_order_id']),
            models.Index(fields=['status', 'created_at']),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['booking'],
                condition=Q(status='CAPTURED'),
                name='unique_captured_payment_per_booking',
            ),
        ]

    @property
    def amount_rupees(self) -> int:
        return self.amount_paise // 100

    def __str__(self) -> str:
        return f'{self.razorpay_order_id} · {self.booking.booking_ref} ({self.status})'


class WebhookEvent(models.Model):
    provider = models.CharField(max_length=24, default='RAZORPAY')
    event_id = models.CharField(max_length=120, unique=True)
    event_type = models.CharField(max_length=80)
    signature = models.CharField(max_length=128)
    payload = models.JSONField(default=dict)
    processed = models.BooleanField(default=False)
    processing_error = models.TextField(blank=True, default='')
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='reviewed_webhook_events',
    )
    review_note = models.CharField(max_length=255, blank=True, default='')
    received_at = models.DateTimeField(auto_now_add=True)
    processed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-received_at']
        indexes = [
            models.Index(fields=['event_type', 'processed']),
            models.Index(fields=['received_at']),
            models.Index(fields=['processed', 'reviewed_at']),
        ]

    def __str__(self) -> str:
        return f'{self.event_type} ({self.event_id})'


class PaymentOrderAttempt(models.Model):
    """Idempotency and recovery record for Razorpay order creation outside DB row locks."""

    class Status(models.TextChoices):
        IN_PROGRESS = 'IN_PROGRESS', 'In Progress'
        SUCCEEDED = 'SUCCEEDED', 'Succeeded'
        FAILED = 'FAILED', 'Failed'
        AMBIGUOUS = 'AMBIGUOUS', 'Ambiguous / Timed Out'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    booking = models.ForeignKey(Booking, on_delete=models.PROTECT, related_name='order_attempts')
    idempotency_key = models.CharField(max_length=80, unique=True)
    amount_paise = models.PositiveIntegerField()
    currency = models.CharField(max_length=8, default='INR')
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.IN_PROGRESS)
    reservation_generation = models.PositiveIntegerField(default=1)
    razorpay_order_id = models.CharField(max_length=64, blank=True, default='')
    error_message = models.TextField(blank=True, default='')
    recovery_attempts = models.PositiveIntegerField(default=0)
    last_error_classification = models.CharField(max_length=64, blank=True, default='')
    last_recovery_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['booking', 'status', 'expires_at']),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['booking'],
                condition=Q(status='IN_PROGRESS'),
                name='unique_in_progress_order_attempt_per_booking',
            ),
        ]

    def __str__(self) -> str:
        return f'{self.booking.booking_ref} · {self.status} ({self.idempotency_key})'


class FinancialEvent(models.Model):
    """
    Append-only auditable ledger for gateway-side refunds, disputes, reversals,
    and unresolved webhook financial notifications without weakening the no-refund policy.
    """

    class ResolutionStatus(models.TextChoices):
        LINKED = 'LINKED', 'Linked to Payment/Booking'
        UNRESOLVED = 'UNRESOLVED', 'Unresolved / Requires Admin Review'
        ACKNOWLEDGED = 'ACKNOWLEDGED', 'Reviewed / Acknowledged'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    webhook_event = models.OneToOneField(
        WebhookEvent,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='financial_event',
    )
    payment = models.ForeignKey(
        Payment,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='financial_events',
    )
    booking = models.ForeignKey(
        Booking,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='financial_events',
    )
    provider = models.CharField(max_length=24, default='RAZORPAY')
    event_type = models.CharField(max_length=80)
    external_event_id = models.CharField(max_length=120, unique=True)
    gateway_entity_id = models.CharField(max_length=64, blank=True, default='')
    razorpay_order_id = models.CharField(max_length=64, blank=True, default='')
    razorpay_payment_id = models.CharField(max_length=64, blank=True, default='')
    amount_paise = models.PositiveBigIntegerField(null=True, blank=True)
    currency = models.CharField(max_length=8, blank=True, default='')
    resolution_status = models.CharField(
        max_length=24,
        choices=ResolutionStatus.choices,
        default=ResolutionStatus.UNRESOLVED,
    )
    payment_status_snapshot = models.CharField(max_length=24, blank=True, default='')
    summary = models.TextField(blank=True, default='')
    raw_metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['resolution_status', 'created_at']),
            models.Index(fields=['event_type', 'created_at']),
            models.Index(fields=['razorpay_payment_id']),
            models.Index(fields=['razorpay_order_id']),
        ]

    def __str__(self) -> str:
        return f'{self.event_type} · {self.resolution_status} ({self.external_event_id})'


class ReconciliationRun(models.Model):
    """Durable, PII-free operational telemetry for scheduled, admin, and CLI reconciliation runs."""

    class Trigger(models.TextChoices):
        SCHEDULED = 'SCHEDULED', 'Scheduled Cron'
        ADMIN = 'ADMIN', 'Admin Manual'
        CLI = 'CLI', 'Management Command'
        SYSTEM = 'SYSTEM', 'System / Unknown'

    class Status(models.TextChoices):
        RUNNING = 'RUNNING', 'Running'
        SUCCEEDED = 'SUCCEEDED', 'Succeeded'
        STOPPED_EARLY = 'STOPPED_EARLY', 'Stopped at Deadline'
        FAILED = 'FAILED', 'Failed / Completed with Errors'
        SKIPPED_OVERLAP = 'SKIPPED_OVERLAP', 'Skipped (Lock Held)'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    trigger = models.CharField(max_length=24, choices=Trigger.choices, default=Trigger.SYSTEM)
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.RUNNING)
    worker_id = models.CharField(max_length=64, blank=True, default='')
    older_than_minutes = models.PositiveIntegerField(default=0)
    max_bookings = models.PositiveIntegerField(default=50)
    started_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    checked_count = models.PositiveIntegerField(default=0)
    confirmed_count = models.PositiveIntegerField(default=0)
    manual_review_count = models.PositiveIntegerField(default=0)
    uncertain_count = models.PositiveIntegerField(default=0)
    expired_count = models.PositiveIntegerField(default=0)
    recovered_orders_count = models.PositiveIntegerField(default=0)
    error_count = models.PositiveIntegerField(default=0)
    error_classifications = models.JSONField(default=list, blank=True)
    last_error = models.TextField(blank=True, default='')

    class Meta:
        ordering = ['-started_at']
        indexes = [
            models.Index(fields=['status', 'completed_at']),
            models.Index(fields=['started_at']),
        ]

    def __str__(self) -> str:
        return f'ReconcileRun {self.status} ({self.started_at})'


class OpsAlertState(models.Model):
    """
    Persistent deduplication, cooldown, escalation, and delivery-status state per operational alert code.
    Never stores participant PII or secrets.
    """

    class DeliveryStatus(models.TextChoices):
        SENT = 'SENT', 'Sent'
        PARTIAL = 'PARTIAL', 'Partially Delivered'
        FAILED = 'FAILED', 'Delivery Failed'
        SKIPPED_NO_CONFIG = 'SKIPPED_NO_CONFIG', 'Skipped (Not Configured)'
        COOLDOWN = 'COOLDOWN', 'Suppressed (Cooldown)'
        RESOLVED = 'RESOLVED', 'Resolved'

    alert_code = models.CharField(max_length=64, unique=True)
    is_active = models.BooleanField(default=False)
    last_severity = models.CharField(max_length=16, blank=True, default='')
    last_count = models.PositiveIntegerField(default=0)
    last_oldest_age_minutes = models.FloatField(null=True, blank=True)
    first_detected_at = models.DateTimeField(null=True, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    last_notified_at = models.DateTimeField(null=True, blank=True)
    cooldown_until = models.DateTimeField(null=True, blank=True)
    delivered_recipient_hashes = models.JSONField(default=list, blank=True)
    last_attempt_at = models.DateTimeField(null=True, blank=True)
    last_delivery_status = models.CharField(
        max_length=24,
        choices=DeliveryStatus.choices,
        default=DeliveryStatus.RESOLVED,
    )
    last_delivery_error = models.CharField(max_length=255, blank=True, default='')
    delivery_attempts = models.PositiveIntegerField(default=0)
    successful_deliveries = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['alert_code']

    def __str__(self) -> str:
        return f'{self.alert_code} ({self.last_severity or "IDLE"} · {self.last_delivery_status})'