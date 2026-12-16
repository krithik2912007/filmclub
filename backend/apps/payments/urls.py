from django.urls import path
from .views import (
    AdminBookingRefundView,
    AdminFinanceSummaryView,
    AdminReconcilePaymentsView,
    CreatePaymentOrderView,
    FreeBookingConfirmView,
    RazorpayWebhookView,
    VerifyPaymentView,
)

urlpatterns = [
    path('payments/orders/', CreatePaymentOrderView.as_view(), name='payment-order-create'),
    path('payments/verify/', VerifyPaymentView.as_view(), name='payment-verify'),
    path('payments/free-confirm/', FreeBookingConfirmView.as_view(), name='payment-free-confirm'),
    path('webhooks/razorpay/', RazorpayWebhookView.as_view(), name='razorpay-webhook'),
    path('admin/payments/reconcile/', AdminReconcilePaymentsView.as_view(), name='admin-payment-reconcile'),
    path('admin/finance/summary/', AdminFinanceSummaryView.as_view(), name='admin-finance-summary'),
    path('admin/bookings/<uuid:booking_id>/refund/', AdminBookingRefundView.as_view(), name='admin-booking-refund'),
]