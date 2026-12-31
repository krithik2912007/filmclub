from django.urls import path
from .views import (
    AdminBookingExportCSVView,
    AdminBookingInvestigationNoteView,
    AdminBookingInvestigationView,
    AdminBookingListView,
    BookingCreateView,
    MyBookingDetailView,
    MyBookingResumeView,
    MyBookingsListView,
    MyBookingSyncPaymentView,
)

urlpatterns = [
    path('bookings/', BookingCreateView.as_view(), name='booking-create'),
    path('bookings/mine/', MyBookingsListView.as_view(), name='booking-mine'),
    path('bookings/<uuid:id>/', MyBookingDetailView.as_view(), name='booking-detail'),
    path('bookings/<uuid:id>/resume/', MyBookingResumeView.as_view(), name='booking-resume'),
    path('bookings/<uuid:id>/sync-payment/', MyBookingSyncPaymentView.as_view(), name='booking-sync-payment'),
    path('admin/bookings/', AdminBookingListView.as_view(), name='admin-booking-list'),
    path('admin/bookings/<uuid:id>/investigation/', AdminBookingInvestigationView.as_view(), name='admin-booking-investigation'),
    path('admin/bookings/<uuid:id>/investigation-note/', AdminBookingInvestigationNoteView.as_view(), name='admin-booking-investigation-note'),
    path('admin/bookings/export.csv', AdminBookingExportCSVView.as_view(), name='admin-booking-export-csv'),
]
