from django.urls import path
from .views import AdminOutboxFlushView, AdminOutboxListView, InternalOutboxFlushView

urlpatterns = [
    path('admin/outbox/', AdminOutboxListView.as_view(), name='admin-outbox-list'),
    path('admin/outbox/flush/', AdminOutboxFlushView.as_view(), name='admin-outbox-flush'),
    path('internal/outbox/flush/', InternalOutboxFlushView.as_view(), name='internal-outbox-flush'),
]