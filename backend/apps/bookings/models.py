import secrets
import uuid
from django.conf import settings
from django.db import models
from django.db.models import Q

from apps.events.models import Event


def generate_booking_ref() -> str:
    return f'FF27-{secrets.token_hex(3).upper()}'


class Booking(models.Model):
    class Status(models.TextChoices):
        PENDING_PAYMENT = 'PENDING_PAYMENT', 'Pending Payment'
        PAYMENT_UNCERTAIN = 'PAYMENT_UNCERTAIN', 'Payment Processing / Uncertain'
        CONFIRMED = 'CONFIRMED', 'Confirmed'
        PAYMENT_FAILED = 'PAYMENT_FAILED', 'Payment Failed'
        EXPIRED = 'EXPIRED', 'Expired'
        MANUAL_REVIEW_REQUIRED = 'MANUAL_REVIEW_REQUIRED', 'Manual Review Required'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    booking_ref = models.CharField(max_length=24, unique=True, default=generate_booking_ref)
    event = models.ForeignKey(Event, on_delete=models.PROTECT, related_name='bookings')
    leader = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='bookings',
    )
    team_name = models.CharField(max_length=120, blank=True, default='')
    booking_type = models.CharField(
        max_length=16,
        choices=Event.RegistrationMode.choices,
        default=Event.RegistrationMode.TEAM,
    )
    status = models.CharField(
        max_length=24,
        choices=Status.choices,
        default=Status.PENDING_PAYMENT,
    )
    reservation_generation = models.PositiveIntegerField(default=1)
    amount_paise = models.PositiveIntegerField()
    currency = models.CharField(max_length=8, default='INR')
    submission_link = models.URLField(blank=True, default='')
    reservation_expires_at = models.DateTimeField(null=True, blank=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['event', 'status', 'reservation_expires_at']),
            models.Index(fields=['leader', 'status']),
            models.Index(fields=['booking_ref']),
            models.Index(fields=['reservation_expires_at']),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['event', 'leader'],
                condition=Q(status__in=['PENDING_PAYMENT', 'PAYMENT_UNCERTAIN', 'CONFIRMED']),
                name='unique_active_booking_per_leader_event',
            ),
        ]

    @property
    def amount_rupees(self) -> int:
        return self.amount_paise // 100

    def __str__(self) -> str:
        return f'{self.booking_ref} · {self.event.official_name} ({self.status})'


class BookingMember(models.Model):
    class YearOfStudy(models.TextChoices):
        YEAR_1 = 'I Year', 'I Year'
        YEAR_2 = 'II Year', 'II Year'
        YEAR_3 = 'III Year', 'III Year'
        YEAR_4 = 'IV Year', 'IV Year'

    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name='members')
    full_name = models.CharField(max_length=150)
    email = models.EmailField()
    phone = models.CharField(max_length=24)
    college = models.CharField(max_length=180)
    department = models.CharField(max_length=120, blank=True, default='')
    year_of_study = models.CharField(
        max_length=40,
        choices=YearOfStudy.choices,
        blank=True,
        default='',
    )
    role_in_team = models.CharField(max_length=80, blank=True, default='')
    is_leader = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-is_leader', 'id']
        indexes = [
            models.Index(fields=['email']),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['booking', 'email'],
                name='unique_member_email_per_booking',
            ),
            models.UniqueConstraint(
                fields=['booking', 'phone'],
                name='unique_member_phone_per_booking',
            ),
        ]

    def __str__(self) -> str:
        role = 'Leader' if self.is_leader else 'Member'
        return f'{self.full_name} ({role})'
