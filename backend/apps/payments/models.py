import uuid
from django.db import models
from apps.bookings.models import Booking


class Payment(models.Model):
    class Provider(models.TextChoices):
        RAZORPAY = 'RAZORPAY', 'Razorpay'

    class Status(models.TextChoices):
        CREATED = 'CREATED', 'Order Created'
        AUTHORIZED = 'AUTHORIZED', 'Authorized'
        CAPTURED = 'CAPTURED', 'Captured'
        FAILED = 'FAILED', 'Failed'
        REFUND_PENDING = 'REFUND_PENDING', 'Refund Pending'
        REFUNDED = 'REFUNDED', 'Refunded'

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
    received_at = models.DateTimeField(auto_now_add=True)
    processed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-received_at']
        indexes = [
            models.Index(fields=['event_type', 'processed']),
            models.Index(fields=['received_at']),
        ]

    def __str__(self) -> str:
        return f'{self.event_type} ({self.event_id})'