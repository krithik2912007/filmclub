import hmac
from django.conf import settings
from django.db import DatabaseError
from django.db.models import Count, Q
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt
from rest_framework import generics, serializers, status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from common.pagination import StandardPagination
from common.permissions import IsFinanceAdmin, IsSuperOrTechAdmin
from common.throttling import ResilientScopedRateThrottle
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
            'dedupe_key',
            'booking_ref',
            'status',
            'attempts',
            'max_attempts',
            'next_retry_at',
            'locked_until',
            'last_error',
            'provider_message_id',
            'sent_at',
            'created_at',
        ]


class AdminOutboxListView(generics.ListAPIView):
    permission_classes = [IsFinanceAdmin]
    serializer_class = EmailOutboxSerializer
    pagination_class = StandardPagination

    def get_queryset(self):
        qs = EmailOutbox.objects.select_related('booking').order_by('-created_at')
        status_filter = (self.request.query_params.get('status') or '').strip().upper()
        if status_filter:
            qs = qs.filter(status=status_filter)
        return qs

    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        agg = EmailOutbox.objects.aggregate(
            pending=Count('id', filter=Q(status=EmailOutbox.Status.PENDING)),
            processing=Count('id', filter=Q(status=EmailOutbox.Status.PROCESSING)),
            sent=Count('id', filter=Q(status=EmailOutbox.Status.SENT)),
            failed=Count('id', filter=Q(status=EmailOutbox.Status.FAILED)),
            expired=Count('id', filter=Q(status=EmailOutbox.Status.EXPIRED)),
        )
        response.data['counts'] = {k: int(v or 0) for k, v in agg.items()}
        return response


class AdminOutboxFlushView(APIView):
    permission_classes = [IsSuperOrTechAdmin]
    throttle_classes = [ResilientScopedRateThrottle]
    throttle_scope = 'admin_write'

    def post(self, request):
        stats = flush_email_outbox(max_items=25, ignore_backoff=True, deadline_seconds=20.0)
        return Response(stats, status=status.HTTP_200_OK)


@method_decorator(csrf_exempt, name='dispatch')
class InternalOutboxFlushView(APIView):
    """Secret-authenticated POST endpoint for scheduled outbox flushes without exposing PII."""

    authentication_classes = []
    permission_classes = [AllowAny]
    http_method_names = ['post']

    def post(self, request):
        expected_secret = (getattr(settings, 'INTERNAL_CRON_SECRET', '') or '').strip()
        if not expected_secret or 'replace_with' in expected_secret.lower():
            return Response(
                {'detail': 'Internal outbox flush secret is not configured.'},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        provided_secret = (request.headers.get('X-Cron-Secret') or '').strip()
        if not provided_secret or not hmac.compare_digest(provided_secret, expected_secret):
            return Response(
                {'detail': 'Invalid cron secret.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        try:
            stats = flush_email_outbox(max_items=10, deadline_seconds=18.0)
        except DatabaseError:
            return Response(
                {'status': 'db_unavailable', 'detail': 'Database unavailable during scheduled outbox flush.'},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        return Response(stats, status=status.HTTP_200_OK)