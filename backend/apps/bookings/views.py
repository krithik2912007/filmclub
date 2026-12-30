import csv
from django.db.models import Exists, OuterRef, Q
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import generics, status
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.events.models import Event
from common.permissions import IsAnyOperationsAdmin, is_coordinator_only
from common.throttling import ResilientScopedRateThrottle
from .models import Booking, BookingMember
from .serializers import (
    AdminBookingSerializer,
    BookingCreateSerializer,
    BookingResumeSerializer,
    BookingSerializer,
    BookingUpdateSerializer,
    annotate_booking_payment_flags,
)
from .services import (
    BookingConflictError,
    create_booking_with_members,
    resume_booking_reservation,
    update_unpaid_booking,
)


def _safe_csv_cell(value: object) -> str:
    text = '' if value is None else str(value)
    if text.startswith(('=', '+', '-', '@', '\t', '\r')):
        return f"'{text}"
    return text


class BookingCreateView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [ResilientScopedRateThrottle]
    throttle_scope = 'booking_create'

    def post(self, request):
        serializer = BookingCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            booking = create_booking_with_members(
                leader=request.user,
                event_slug=serializer.validated_data['event_slug'],
                team_name=serializer.validated_data['team_name'],
                submission_link=serializer.validated_data['submission_link'],
                members_data=serializer.validated_data['members'],
            )
        except BookingConflictError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)

        booking = annotate_booking_payment_flags(
            Booking.objects.select_related('event')
            .prefetch_related('members', 'event__assigned_coordinators')
        ).get(pk=booking.pk)
        return Response(
            BookingSerializer(booking, context={'request': request}).data,
            status=status.HTTP_201_CREATED,
        )


class MyBookingsListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = BookingSerializer
    pagination_class = None

    def get_queryset(self):
        return annotate_booking_payment_flags(
            Booking.objects.filter(leader=self.request.user)
            .select_related('event', 'ticket')
            .prefetch_related('members', 'event__assigned_coordinators')
            .order_by('-created_at')
        )


class MyBookingDetailView(generics.RetrieveUpdateAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = BookingSerializer
    lookup_field = 'id'
    http_method_names = ['get', 'patch', 'head', 'options']

    def get_queryset(self):
        return annotate_booking_payment_flags(
            Booking.objects.filter(leader=self.request.user)
            .select_related('event', 'ticket')
            .prefetch_related('members', 'event__assigned_coordinators')
        )

    def patch(self, request, *args, **kwargs):
        return self.partial_update(request, *args, **kwargs)

    def update(self, request, *args, **kwargs):
        self.get_object()
        serializer = BookingUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            booking = update_unpaid_booking(
                booking_id=kwargs['id'],
                user=request.user,
                team_name=serializer.validated_data['team_name'],
                submission_link=serializer.validated_data['submission_link'],
                members_data=serializer.validated_data['members'],
            )
        except BookingConflictError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        return Response(BookingSerializer(booking, context={'request': request}).data)


class MyBookingSyncPaymentView(APIView):
    """
    Rate-limited participant self-reconciliation endpoint (`POST /api/bookings/<id>/sync-payment/`).
    Recovers captured/authorized/ambiguous gateway states truthfully without creating new orders.
    """

    permission_classes = [IsAuthenticated]
    throttle_classes = [ResilientScopedRateThrottle]
    throttle_scope = 'payment_sync'

    def post(self, request, id):
        from apps.payments.services import sync_booking_payment_status

        result = sync_booking_payment_status(booking_id=id, user=request.user)
        serialized_booking = BookingSerializer(result['booking'], context={'request': request}).data
        if result.get('ineligible'):
            return Response(
                {
                    'detail': result['message'],
                    'sync_outcome': result['sync_outcome'],
                    'gateway_checked': result['gateway_checked'],
                    'gateway_reachable': result['gateway_reachable'],
                    'gateway_payment_state': result['gateway_payment_state'],
                    'booking': serialized_booking,
                },
                status=status.HTTP_409_CONFLICT,
            )
        return Response(
            {
                'sync_outcome': result['sync_outcome'],
                'gateway_checked': result['gateway_checked'],
                'gateway_reachable': result['gateway_reachable'],
                'gateway_payment_state': result['gateway_payment_state'],
                'message': result['message'],
                'booking': serialized_booking,
            },
            status=status.HTTP_200_OK,
        )


class MyBookingResumeView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [ResilientScopedRateThrottle]
    throttle_scope = 'booking_create'

    def post(self, request, id):
        serializer = BookingResumeSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        try:
            booking = resume_booking_reservation(
                booking_id=id,
                user=request.user,
                team_name=serializer.validated_data.get('team_name'),
                submission_link=serializer.validated_data.get('submission_link'),
                members_data=serializer.validated_data.get('members'),
            )
        except BookingConflictError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        return Response(BookingSerializer(booking, context={'request': request}).data)


class MyBookingSyncPaymentView(APIView):
    """
    Rate-limited participant self-reconciliation endpoint (`POST /api/bookings/<id>/sync-payment/`).
    Recovers captured/authorized/ambiguous gateway states truthfully without creating new orders.
    """

    permission_classes = [IsAuthenticated]
    throttle_classes = [ResilientScopedRateThrottle]
    throttle_scope = 'payment_sync'

    def post(self, request, id):
        from apps.payments.services import sync_booking_payment_status

        result = sync_booking_payment_status(booking_id=id, user=request.user)
        serialized_booking = BookingSerializer(result['booking'], context={'request': request}).data
        if result.get('ineligible'):
            return Response(
                {
                    'detail': result['message'],
                    'sync_outcome': result['sync_outcome'],
                    'gateway_checked': result['gateway_checked'],
                    'gateway_reachable': result['gateway_reachable'],
                    'gateway_payment_state': result['gateway_payment_state'],
                    'booking': serialized_booking,
                },
                status=status.HTTP_409_CONFLICT,
            )
        return Response(
            {
                'sync_outcome': result['sync_outcome'],
                'gateway_checked': result['gateway_checked'],
                'gateway_reachable': result['gateway_reachable'],
                'gateway_payment_state': result['gateway_payment_state'],
                'message': result['message'],
                'booking': serialized_booking,
            },
            status=status.HTTP_200_OK,
        )


def _filtered_admin_bookings_qs(request, *, prefetch_payments: bool = False):
    qs = annotate_booking_payment_flags(
        Booking.objects.select_related('event', 'ticket').order_by('-created_at')
    )
    if prefetch_payments:
        qs = qs.select_related('leader').prefetch_related('members', 'payments')
    else:
        qs = qs.prefetch_related('members')

    user = request.user
    event_slug = (request.query_params.get('event_slug') or '').strip()
    status_filter = (request.query_params.get('status') or '').strip()
    q = (request.query_params.get('q') or '').strip()

    if is_coordinator_only(user):
        assigned_sq = Event.assigned_coordinators.through.objects.filter(
            event_id=OuterRef('event_id'),
            user_id=user.pk,
        )
        qs = qs.filter(Exists(assigned_sq))
        if event_slug and not Event.objects.filter(slug=event_slug, assigned_coordinators=user).exists():
            raise PermissionDenied('You do not have access to bookings for this event.')

    if event_slug:
        qs = qs.filter(event__slug=event_slug)
    if status_filter:
        qs = qs.filter(status=status_filter)
    if q:
        member_match = BookingMember.objects.filter(
            booking_id=OuterRef('pk'),
            full_name__icontains=q,
        )
        qs = qs.filter(
            Q(booking_ref__icontains=q)
            | Q(team_name__icontains=q)
            | Q(leader__email__icontains=q)
            | Exists(member_match)
        )
    return qs


class AdminBookingListView(generics.ListAPIView):
    permission_classes = [IsAnyOperationsAdmin]
    serializer_class = AdminBookingSerializer

    def get_queryset(self):
        return _filtered_admin_bookings_qs(self.request, prefetch_payments=False)


class AdminBookingExportCSVView(APIView):
    permission_classes = [IsAnyOperationsAdmin]

    def get(self, request):
        bookings = _filtered_admin_bookings_qs(request, prefetch_payments=True)
        response = HttpResponse(content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = 'attachment; filename="filmfest2027-bookings.csv"'

        writer = csv.writer(response)
        writer.writerow([
            'Booking Ref',
            'Event',
            'Status',
            'Mode',
            'Team Name',
            'Amount (INR)',
            'Payment ID',
            'Ticket Code',
            'Ticket Status',
            'Member Count',
            'Leader Name',
            'Leader Email',
            'Leader Phone',
            'Leader College',
            'Roster',
            'Created At',
        ])

        for b in bookings:
            members = list(b.members.all())
            leader_member = next((m for m in members if m.is_leader), members[0] if members else None)
            captured_payment = next(
                (p for p in b.payments.all() if p.razorpay_payment_id),
                None,
            )
            ticket = getattr(b, 'ticket', None)
            roster = '; '.join(
                f'{m.full_name} <{m.email}> ({m.year_of_study + ", " if m.year_of_study else ""}{m.college})'
                for m in members
            )
            writer.writerow([
                _safe_csv_cell(b.booking_ref),
                _safe_csv_cell(b.event.official_name),
                _safe_csv_cell(b.status),
                _safe_csv_cell(b.booking_type),
                _safe_csv_cell(b.team_name),
                _safe_csv_cell(b.amount_rupees),
                _safe_csv_cell(captured_payment.razorpay_payment_id if captured_payment else ''),
                _safe_csv_cell(ticket.ticket_code if ticket else ''),
                _safe_csv_cell(ticket.status if ticket else ''),
                _safe_csv_cell(len(members)),
                _safe_csv_cell(leader_member.full_name if leader_member else b.leader.full_name),
                _safe_csv_cell(leader_member.email if leader_member else b.leader.email),
                _safe_csv_cell(leader_member.phone if leader_member else b.leader.phone),
                _safe_csv_cell(leader_member.college if leader_member else ''),
                _safe_csv_cell(roster),
                _safe_csv_cell(b.created_at.isoformat()),
            ])

        return response
