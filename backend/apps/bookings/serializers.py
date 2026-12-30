from django.db.models import Exists, OuterRef
from django.utils import timezone
from rest_framework import serializers
from apps.events.serializers import EventPublicSerializer, EventSummarySerializer
from apps.payments.models import Payment, PaymentOrderAttempt
from apps.tickets.serializers import TicketPublicSerializer
from .models import Booking, BookingMember


def annotate_booking_payment_flags(queryset):
    """Annotate boolean payment-state flags on Booking querysets in 0 extra SQL queries."""
    return queryset.annotate(
        _has_open_payment=Exists(
            Payment.objects.filter(
                booking_id=OuterRef('pk'),
                status__in=[Payment.Status.CREATED, Payment.Status.AUTHORIZED],
            )
        ),
        _has_open_attempt=Exists(
            PaymentOrderAttempt.objects.filter(
                booking_id=OuterRef('pk'),
                status__in=[PaymentOrderAttempt.Status.IN_PROGRESS, PaymentOrderAttempt.Status.AMBIGUOUS],
            )
        ),
        _has_authorized_pay=Exists(
            Payment.objects.filter(
                booking_id=OuterRef('pk'),
                status=Payment.Status.AUTHORIZED,
            )
        ),
    )


class BookingMemberInputSerializer(serializers.Serializer):
    full_name = serializers.CharField(max_length=150)
    email = serializers.EmailField()
    phone = serializers.CharField(max_length=24)
    college = serializers.CharField(max_length=180)
    department = serializers.CharField(max_length=120, required=False, allow_blank=True, default='')
    year_of_study = serializers.ChoiceField(choices=BookingMember.YearOfStudy.choices)
    role_in_team = serializers.CharField(max_length=80, required=False, allow_blank=True, default='')
    is_leader = serializers.BooleanField(required=False, default=False)


class BookingCreateSerializer(serializers.Serializer):
    event_slug = serializers.SlugField()
    team_name = serializers.CharField(max_length=120, required=False, allow_blank=True, default='')
    submission_link = serializers.URLField(required=False, allow_blank=True, default='')
    members = BookingMemberInputSerializer(many=True, min_length=1)


class BookingUpdateSerializer(serializers.Serializer):
    team_name = serializers.CharField(max_length=120, required=False, allow_blank=True, default='')
    submission_link = serializers.URLField(required=False, allow_blank=True, default='')
    members = BookingMemberInputSerializer(many=True, min_length=1)


class BookingResumeSerializer(serializers.Serializer):
    team_name = serializers.CharField(max_length=120, required=False, allow_blank=True)
    submission_link = serializers.URLField(required=False, allow_blank=True)
    members = BookingMemberInputSerializer(many=True, min_length=1, required=False)


class BookingMemberSerializer(serializers.ModelSerializer):
    class Meta:
        model = BookingMember
        fields = [
            'id',
            'full_name',
            'email',
            'phone',
            'college',
            'department',
            'year_of_study',
            'role_in_team',
            'is_leader',
        ]


class BookingSerializer(serializers.ModelSerializer):
    amount_rupees = serializers.IntegerField(read_only=True)
    event = EventPublicSerializer(read_only=True)
    members = BookingMemberSerializer(many=True, read_only=True)
    ticket = serializers.SerializerMethodField()
    remaining_seconds = serializers.SerializerMethodField()
    has_unresolved_payment = serializers.SerializerMethodField()
    has_authorized_payment = serializers.SerializerMethodField()
    can_resume = serializers.SerializerMethodField()

    class Meta:
        model = Booking
        fields = [
            'id',
            'booking_ref',
            'event',
            'team_name',
            'booking_type',
            'status',
            'amount_paise',
            'amount_rupees',
            'currency',
            'submission_link',
            'reservation_expires_at',
            'remaining_seconds',
            'has_unresolved_payment',
            'has_authorized_payment',
            'can_resume',
            'confirmed_at',
            'created_at',
            'members',
            'ticket',
        ]

    def get_ticket(self, obj: Booking):
        try:
            ticket = obj.ticket
        except Exception:
            return None
        if not ticket:
            return None
        return TicketPublicSerializer(ticket).data

    def get_remaining_seconds(self, obj: Booking) -> int:
        if obj.status != Booking.Status.PENDING_PAYMENT or not obj.reservation_expires_at:
            return 0
        delta = (obj.reservation_expires_at - timezone.now()).total_seconds()
        return max(0, int(delta))

    def _unresolved_flags(self, obj: Booking) -> tuple[bool, bool]:
        if hasattr(obj, '_has_open_payment') and hasattr(obj, '_has_open_attempt') and hasattr(obj, '_has_authorized_pay'):
            return (
                bool(obj._has_open_payment or obj._has_open_attempt),
                bool(obj._has_authorized_pay),
            )

        cache = getattr(obj, '_prefetched_objects_cache', {})
        if 'payments' in cache:
            payments = list(cache['payments'])
            has_pay = any(
                p.status in {Payment.Status.CREATED, Payment.Status.AUTHORIZED}
                for p in payments
            )
            has_auth = any(p.status == Payment.Status.AUTHORIZED for p in payments)
        else:
            pay_statuses = list(
                obj.payments.filter(
                    status__in=[Payment.Status.CREATED, Payment.Status.AUTHORIZED]
                ).values_list('status', flat=True)
            )
            has_pay = bool(pay_statuses)
            has_auth = Payment.Status.AUTHORIZED in pay_statuses

        if 'order_attempts' in cache:
            has_att = any(
                a.status in {PaymentOrderAttempt.Status.IN_PROGRESS, PaymentOrderAttempt.Status.AMBIGUOUS}
                for a in cache['order_attempts']
            )
        else:
            has_att = obj.order_attempts.filter(
                status__in=[PaymentOrderAttempt.Status.IN_PROGRESS, PaymentOrderAttempt.Status.AMBIGUOUS]
            ).exists()

        return (has_pay or has_att), has_auth

    def get_has_unresolved_payment(self, obj: Booking) -> bool:
        if obj.status == Booking.Status.CONFIRMED:
            return False
        has_unresolved, _ = self._unresolved_flags(obj)
        return has_unresolved or obj.status == Booking.Status.PAYMENT_UNCERTAIN

    def get_has_authorized_payment(self, obj: Booking) -> bool:
        if obj.status == Booking.Status.CONFIRMED:
            return False
        _, has_auth = self._unresolved_flags(obj)
        return has_auth

    def get_can_resume(self, obj: Booking) -> bool:
        if obj.status not in {
            Booking.Status.EXPIRED,
            Booking.Status.PAYMENT_FAILED,
            Booking.Status.PENDING_PAYMENT,
        }:
            return False
        if obj.status == Booking.Status.PENDING_PAYMENT and self.get_remaining_seconds(obj) > 0:
            return False
        return not self.get_has_unresolved_payment(obj)


class AdminBookingSerializer(BookingSerializer):
    """Lightweight booking serializer for paginated admin lists without nested coordinator/rules payloads."""

    event = EventSummarySerializer(read_only=True)
