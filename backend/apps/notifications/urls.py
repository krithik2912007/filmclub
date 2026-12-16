from django.urls import path
from .views import AdminOutboxFlushView, AdminOutboxListView

urlpatterns = [
    path('admin/outbox/', AdminOutboxListView.as_view(), name='admin-outbox-list'),
    path('admin/outbox/flush/', AdminOutboxFlushView.as_view(), name='admin-outbox-flush'),
]