from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.audit.services import log_audit_event
from common.permissions import (
    IsAdminOnly,
    IsCheckInStaff,
    get_coordinator_event_ids,
    is_coordinator_only,
)
from common.throttling import ResilientScopedRateThrottle

from .models import Ticket
from .serializers import (
    AdminRevokeTicketSerializer,
    CheckInScanInputSerializer,
    TicketPublicSerializer,
)
from .services import admit_ticket_atomically, get_checkin_stats, lookup_ticket_for_checkin


class MyTicketDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, booking_id):
        ticket = get_object_or_404(
            Ticket.objects.select_related('booking'),
            booking_id=booking_id,
            booking__leader=request.user,
        )
        return Response(TicketPublicSerializer(ticket).data)


class CheckInLookupView(APIView):
    permission_classes = [IsCheckInStaff]
    throttle_classes = [ResilientScopedRateThrottle]
    throttle_scope = 'checkin_scan'

    def post(self, request):
        serializer = CheckInScanInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        allowed_event_ids = (
            get_coordinator_event_ids(request.user)
            if is_coordinator_only(request.user)
            else None
        )
        result = lookup_ticket_for_checkin(
            qr_payload=serializer.validated_data['qr_payload'],
            ticket_code=serializer.validated_data['ticket_code'],
            event_slug=serializer.validated_data['event_slug'],
            allowed_event_ids=allowed_event_ids,
        )
        http_status = status.HTTP_200_OK if result['found'] else status.HTTP_404_NOT_FOUND
        return Response(result, status=http_status)


class CheckInAdmitView(APIView):
    permission_classes = [IsCheckInStaff]
    throttle_classes = [ResilientScopedRateThrottle]
    throttle_scope = 'checkin_scan'

    def post(self, request):
        serializer = CheckInScanInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        allowed_event_ids = (
            get_coordinator_event_ids(request.user)
            if is_coordinator_only(request.user)
            else None
        )
        payload, http_status = admit_ticket_atomically(
            scanner=request.user,
            qr_payload=serializer.validated_data['qr_payload'],
            ticket_code=serializer.validated_data['ticket_code'],
            event_slug=serializer.validated_data['event_slug'],
            allowed_event_ids=allowed_event_ids,
        )
        return Response(payload, status=http_status)


class CheckInStatsView(APIView):
    permission_classes = [IsCheckInStaff]

    def get(self, request):
        allowed_event_ids = (
            get_coordinator_event_ids(request.user)
            if is_coordinator_only(request.user)
            else None
        )
        return Response(get_checkin_stats(allowed_event_ids=allowed_event_ids), status=status.HTTP_200_OK)


class AdminTicketRevokeView(APIView):
    permission_classes = [IsAdminOnly]
    throttle_classes = [ResilientScopedRateThrottle]
    throttle_scope = 'admin_write'

    def post(self, request, ticket_id):
        ticket = get_object_or_404(Ticket, pk=ticket_id)
        serializer = AdminRevokeTicketSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)

        reason = serializer.validated_data['reason'].strip() or 'Revoked by organizer'
        ticket.status = Ticket.Status.REVOKED
        ticket.revoked_reason = reason
        ticket.save(update_fields=['status', 'revoked_reason'])

        log_audit_event(
            actor=request.user,
            action='TICKET_REVOKED',
            target_type='Ticket',
            target_id=str(ticket.id),
            reason=reason,
            metadata={'ticket_code': ticket.ticket_code, 'booking_ref': ticket.booking.booking_ref},
        )
        return Response(TicketPublicSerializer(ticket).data, status=status.HTTP_200_OK)