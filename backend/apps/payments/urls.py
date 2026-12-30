from django.urls import path
from .views import (
    AdminAuthorizedPaymentListView,
    AdminFailedWebhookListView,
    AdminFinanceSummaryView,
    AdminFinancialEventListView,
    AdminPaymentHealthView,
    AdminPaymentOrderAttemptListView,
    AdminReconcilePaymentsView,
    AdminReconciliationRunListView,
    CreatePaymentOrderView,
    FreeBookingConfirmView,
    InternalOpsAlertCheckView,
    InternalReconcilePaymentsView,
    RazorpayWebhookView,
    VerifyPaymentView,
)

urlpatterns = [
    path('payments/orders/', CreatePaymentOrderView.as_view(), name='payment-order-create'),
    path('payments/verify/', VerifyPaymentView.as_view(), name='payment-verify'),
    path('payments/free-confirm/', FreeBookingConfirmView.as_view(), name='payment-free-confirm'),
    path('webhooks/razorpay/', RazorpayWebhookView.as_view(), name='razorpay-webhook'),
    path('admin/payments/reconcile/', AdminReconcilePaymentsView.as_view(), name='admin-payment-reconcile'),
    path('admin/payments/health/', AdminPaymentHealthView.as_view(), name='admin-payment-health'),
    path('admin/payments/authorized/', AdminAuthorizedPaymentListView.as_view(), name='admin-payment-authorized'),
    path('admin/payments/webhooks/failed/', AdminFailedWebhookListView.as_view(), name='admin-payment-failed-webhooks'),
    path('admin/payments/reconciliation-runs/', AdminReconciliationRunListView.as_view(), name='admin-payment-reconciliation-runs'),
    path('admin/payments/order-attempts/', AdminPaymentOrderAttemptListView.as_view(), name='admin-payment-order-attempts'),
    path('admin/payments/financial-events/', AdminFinancialEventListView.as_view(), name='admin-payment-financial-events'),
    path('admin/finance/summary/', AdminFinanceSummaryView.as_view(), name='admin-finance-summary'),
    path('internal/payments/reconcile/', InternalReconcilePaymentsView.as_view(), name='internal-payment-reconcile'),
    path('internal/ops/alert-check/', InternalOpsAlertCheckView.as_view(), name='internal-ops-alert-check'),
]