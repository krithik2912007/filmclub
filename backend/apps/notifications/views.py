from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from common.permissions import IsAnyOperationsAdmin, IsSuperOrTechAdmin
from .models import EmailOutbox
from .services import flush_email_outbox


class EmailOutboxSerializer(serializers.ModelSerializer):
    booking_ref = serializers.CharField(source='booking.booking_ref', read_only=True, default='')

    class Meta:
        model = EmailOutbox
        fields = [
            'id',
            'recipient_email',
            'subject',
            'template_key',
            'booking_ref',
            'status',
            'attempts',
            'last_error',
            'provider_message_id',
            'sent_at',
            'created_at',
        ]


class AdminOutboxListView(APIView):
    permission_classes = [IsAnyOperationsAdmin]

    def get(self, request):
        items = EmailOutbox.objects.select_related('booking').all()[:50]
        return Response(EmailOutboxSerializer(items, many=True).data)


class AdminOutboxFlushView(APIView):
    permission_classes = [IsSuperOrTechAdmin]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'admin_write'

    def post(self, request):
        stats = flush_email_outbox()
        return Response(stats, status=status.HTTP_200_OK)