from django.db import connection
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView


class HealthCheckView(APIView):
    """Lightweight DB connectivity health check without leaking environment details."""

    permission_classes = [AllowAny]

    def get(self, request):
        try:
            with connection.cursor() as cursor:
                cursor.execute('SELECT 1;')
                cursor.fetchone()
            return Response({'status': 'ok', 'database': 'connected'})
        except Exception:
            return Response({'status': 'degraded', 'database': 'unavailable'}, status=503)
