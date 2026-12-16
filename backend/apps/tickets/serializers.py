from rest_framework import serializers
from .models import Ticket


class TicketPublicSerializer(serializers.ModelSerializer):
    qr_payload = serializers.CharField(read_only=True)

    class Meta:
        model = Ticket
        fields = [
            'id',
            'ticket_code',
            'status',
            'issued_at',
            'checked_in_at',
            'qr_payload',
        ]


class CheckInScanInputSerializer(serializers.Serializer):
    qr_payload = serializers.CharField(max_length=160, required=False, allow_blank=True, default='')
    ticket_code = serializers.CharField(max_length=32, required=False, allow_blank=True, default='')
    event_slug = serializers.SlugField(required=False, allow_blank=True, default='')

    def validate(self, attrs):
        if not attrs.get('qr_payload', '').strip() and not attrs.get('ticket_code', '').strip():
            raise serializers.ValidationError('Provide either qr_payload or ticket_code.')
        return attrs


class AdminRevokeTicketSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=255, required=False, allow_blank=True, default='Revoked by organizer')