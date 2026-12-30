import uuid
from django.db import models
from django.db.models import Q
from apps.bookings.models import Booking


class EmailOutbox(models.Model):
    class Status(models.TextChoices):
        PENDING = 'PENDING', 'Pending'
        PROCESSING = 'PROCESSING', 'Processing'
        SENT = 'SENT', 'Sent'
        FAILED = 'FAILED', 'Failed'
        EXPIRED = 'EXPIRED', 'Expired'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    recipient_email = models.EmailField()
    subject = models.CharField(max_length=200)
    body_text = models.TextField()
    encrypted_body = models.TextField(blank=True, default='')
    sensitive_expires_at = models.DateTimeField(null=True, blank=True)
    template_key = models.CharField(max_length=64, default='GENERIC')
    dedupe_key = models.CharField(max_length=120, blank=True, default='', db_index=True)
    booking = models.ForeignKey(
        Booking,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='outbox_emails',
    )
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    attempts = models.PositiveSmallIntegerField(default=0)
    max_attempts = models.PositiveSmallIntegerField(default=5)
    next_retry_at = models.DateTimeField(null=True, blank=True, db_index=True)
    locked_until = models.DateTimeField(null=True, blank=True, db_index=True)
    locked_by = models.CharField(max_length=64, blank=True, default='')
    last_error = models.TextField(blank=True, default='')
    provider_message_id = models.CharField(max_length=120, blank=True, default='')
    sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['status', 'next_retry_at', 'created_at']),
            models.Index(fields=['status', 'locked_until']),
            models.Index(fields=['recipient_email']),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['dedupe_key'],
                condition=~Q(dedupe_key='') & ~Q(status='FAILED'),
                name='unique_active_outbox_dedupe_key',
            ),
        ]

    def __str__(self) -> str:
        return f'{self.template_key} -> {self.recipient_email} ({self.status})'