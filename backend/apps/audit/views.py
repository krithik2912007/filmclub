from django.db.models import Q
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from common.permissions import IsFinanceAdmin
from .models import AuditLog


class AuditLogSerializer(serializers.ModelSerializer):
    actor_email = serializers.CharField(source='actor.email', read_only=True, default='')

    class Meta:
        model = AuditLog
        fields = [
            'id',
            'actor_email',
            'action',
            'target_type',
            'target_id',
            'reason',
            'metadata',
            'created_at',
        ]


class AdminAuditLogListView(APIView):
    permission_classes = [IsFinanceAdmin]

    def get(self, request):
        qs = AuditLog.objects.select_related('actor').all()
        target_type = (request.query_params.get('target_type') or '').strip()
        target_id = (request.query_params.get('target_id') or '').strip()
        q = (request.query_params.get('q') or '').strip()
        if target_type:
            qs = qs.filter(target_type__iexact=target_type)
        if target_id:
            qs = qs.filter(target_id__icontains=target_id)
        if q:
            qs = qs.filter(
                Q(action__icontains=q)
                | Q(target_id__icontains=q)
                | Q(reason__icontains=q)
                | Q(actor__email__icontains=q)
            )
        logs = qs[:100]
        return Response(AuditLogSerializer(logs, many=True).data)