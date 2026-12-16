from rest_framework import serializers
from apps.events.serializers import EventPublicSerializer
from apps.tickets.serializers import TicketPublicSerializer
from .models import Booking, BookingMember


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
