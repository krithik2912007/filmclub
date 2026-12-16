from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from common.permissions import IsAnyOperationsAdmin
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
    permission_classes = [IsAnyOperationsAdmin]

    def get(self, request):
        logs = AuditLog.objects.select_related('actor').all()[:60]
        return Response(AuditLogSerializer(logs, many=True).data)