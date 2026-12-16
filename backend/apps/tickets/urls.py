from django.urls import path
from .views import (
    AdminTicketRevokeView,
    CheckInAdmitView,
    CheckInLookupView,
    CheckInStatsView,
    MyTicketDetailView,
)

urlpatterns = [
    path('tickets/by-booking/<uuid:booking_id>/', MyTicketDetailView.as_view(), name='my-ticket-detail'),
    path('checkin/lookup/', CheckInLookupView.as_view(), name='checkin-lookup'),
    path('checkin/admit/', CheckInAdmitView.as_view(), name='checkin-admit'),
    path('checkin/stats/', CheckInStatsView.as_view(), name='checkin-stats'),
    path('admin/tickets/<uuid:ticket_id>/revoke/', AdminTicketRevokeView.as_view(), name='admin-ticket-revoke'),
]