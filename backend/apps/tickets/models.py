import hashlib
import hmac
import secrets
import uuid
from django.conf import settings
from django.db import models

from apps.bookings.models import Booking
from apps.events.models import Event


def generate_ticket_code() -> str:
    return f'FF27-TKT-{secrets.token_hex(3).upper()}'


def generate_ticket_nonce() -> str:
    return secrets.token_hex(16)


def build_qr_payload(*, ticket_code: str, booking_id: str, nonce: str) -> str:
    """
    Produce an opaque, HMAC-signed QR token with zero PII or client-forgable structure.
    Format: FF27.<ticket_code>.<24-char-hmac>
    """
    msg = f'{ticket_code}:{booking_id}:{nonce}'.encode('utf-8')
    digest = hmac.new(settings.SECRET_KEY.encode('utf-8'), msg, hashlib.sha256).hexdigest()[:24]
    return f'FF27.{ticket_code}.{digest}'


def hash_qr_payload(qr_payload: str) -> str:
    return hashlib.sha256((qr_payload or '').strip().encode('utf-8')).hexdigest()


class Ticket(models.Model):
    class Status(models.TextChoices):
        ACTIVE = 'ACTIVE', 'Active'
        USED = 'USED', 'Checked In (Used)'
        REVOKED = 'REVOKED', 'Revoked'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    booking = models.OneToOneField(Booking, on_delete=models.PROTECT, related_name='ticket')
    ticket_code = models.CharField(max_length=24, unique=True, default=generate_ticket_code)
    nonce = models.CharField(max_length=64, default=generate_ticket_nonce)
    token_hash = models.CharField(max_length=64, unique=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.ACTIVE)
    issued_at = models.DateTimeField(auto_now_add=True)
    checked_in_at = models.DateTimeField(null=True, blank=True)
    checked_in_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='checked_in_tickets',
    )
    revoked_reason = models.CharField(max_length=255, blank=True, default='')

    class Meta:
        ordering = ['-issued_at']
        indexes = [
            models.Index(fields=['ticket_code']),
            models.Index(fields=['token_hash']),
            models.Index(fields=['status']),
        ]

    @property
    def qr_payload(self) -> str:
        return build_qr_payload(
            ticket_code=self.ticket_code,
            booking_id=str(self.booking_id),
            nonce=self.nonce,
        )

    def __str__(self) -> str:
        return f'{self.ticket_code} · {self.booking.booking_ref} ({self.status})'


class CheckInLog(models.Model):
    class Outcome(models.TextChoices):
        ADMITTED = 'ADMITTED', 'Admitted'
        ALREADY_USED = 'ALREADY_USED', 'Already Used'
        REVOKED = 'REVOKED', 'Ticket Revoked'
        NOT_CONFIRMED = 'NOT_CONFIRMED', 'Booking Not Confirmed'
        INVALID_EVENT = 'INVALID_EVENT', 'Wrong Event Gate'
        UNKNOWN_TOKEN = 'UNKNOWN_TOKEN', 'Unknown or Forged Token'

    ticket = models.ForeignKey(
        Ticket,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='checkin_logs',
    )
    scanner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='checkin_scans',
    )
    event_filter = models.ForeignKey(
        Event,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='checkin_logs',
    )
    scanned_ref = models.CharField(max_length=40, blank=True, default='')
    outcome = models.CharField(max_length=24, choices=Outcome.choices)
    details = models.CharField(max_length=255, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['outcome', 'created_at']),
            models.Index(fields=['created_at']),
        ]

    def __str__(self) -> str:
        return f'{self.outcome} · {self.scanned_ref} @ {self.created_at}'