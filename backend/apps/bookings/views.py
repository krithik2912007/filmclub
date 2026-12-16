import csv
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import generics, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from common.permissions import IsAnyOperationsAdmin
from .models import Booking
from .serializers import BookingCreateSerializer, BookingSerializer
from .services import BookingConflictError, create_booking_with_members


def _safe_csv_cell(value: object) -> str:
    text = '' if value is None else str(value)
    if text.startswith(('=', '+', '-', '@', '\t', '\r')):
        return f"'{text}"
    return text


class BookingCreateView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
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

        booking = Booking.objects.select_related('event').prefetch_related('members').get(pk=booking.pk)
        return Response(
            BookingSerializer(booking, context={'request': request}).data,
            status=status.HTTP_201_CREATED,
        )


class MyBookingsListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = BookingSerializer
    pagination_class = None

    def get_queryset(self):
        return (
            Booking.objects.filter(leader=self.request.user)
            .select_related('event', 'ticket')
            .prefetch_related('members')
            .order_by('-created_at')
        )


class MyBookingDetailView(generics.RetrieveAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = BookingSerializer
    lookup_field = 'id'

    def get_queryset(self):
        return (
            Booking.objects.filter(leader=self.request.user)
            .select_related('event', 'ticket')
            .prefetch_related('members')
        )


class MyBookingCancelView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, id):
        booking = get_object_or_404(Booking, id=id, leader=request.user)
        if booking.status not in {Booking.Status.PENDING_PAYMENT, Booking.Status.PAYMENT_FAILED}:
            return Response(
                {'detail': 'Only pending or failed-payment bookings can be cancelled directly.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        booking.status = Booking.Status.CANCELLED
        booking.reservation_expires_at = timezone.now()
        booking.save(update_fields=['status', 'reservation_expires_at', 'updated_at'])
        booking = Booking.objects.select_related('event', 'ticket').prefetch_related('members').get(pk=booking.pk)
        return Response(BookingSerializer(booking, context={'request': request}).data)


def _filtered_admin_bookings_qs(request):
    qs = (
        Booking.objects.select_related('event', 'leader', 'ticket')
        .prefetch_related('members', 'payments')
        .order_by('-created_at')
    )
    user = request.user
    if (
        getattr(user, 'role', '') == 'EVENT_COORDINATOR'
        and not user.is_superuser
        and not user.is_staff
    ):
        qs = qs.filter(event__assigned_coordinators=user)
    event_slug = (request.query_params.get('event_slug') or '').strip()
    status_filter = (request.query_params.get('status') or '').strip()
    q = (request.query_params.get('q') or '').strip()

    if event_slug:
        qs = qs.filter(event__slug=event_slug)
    if status_filter:
        qs = qs.filter(status=status_filter)
    if q:
        qs = qs.filter(
            Q(booking_ref__icontains=q)
            | Q(team_name__icontains=q)
            | Q(leader__email__icontains=q)
            | Q(members__full_name__icontains=q)
        ).distinct()
    return qs


class AdminBookingListView(generics.ListAPIView):
    permission_classes = [IsAnyOperationsAdmin]
    serializer_class = BookingSerializer
    pagination_class = None

    def get_queryset(self):
        return _filtered_admin_bookings_qs(self.request)[:200]


class AdminBookingExportCSVView(APIView):
    permission_classes = [IsAnyOperationsAdmin]

    def get(self, request):
        bookings = _filtered_admin_bookings_qs(request)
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
