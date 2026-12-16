from django.urls import path
from .views import (
    AdminBookingExportCSVView,
    AdminBookingListView,
    BookingCreateView,
    MyBookingCancelView,
    MyBookingDetailView,
    MyBookingsListView,
)

urlpatterns = [
    path('bookings/', BookingCreateView.as_view(), name='booking-create'),
    path('bookings/mine/', MyBookingsListView.as_view(), name='booking-mine'),
    path('bookings/<uuid:id>/', MyBookingDetailView.as_view(), name='booking-detail'),
    path('bookings/<uuid:id>/cancel/', MyBookingCancelView.as_view(), name='booking-cancel'),
    path('admin/bookings/', AdminBookingListView.as_view(), name='admin-booking-list'),
    path('admin/bookings/export.csv', AdminBookingExportCSVView.as_view(), name='admin-booking-export-csv'),
]
