from django.urls import include, path
from rest_framework.routers import DefaultRouter
from .views import (
    AdminCoordinatorListView,
    AdminEventViewSet,
    PublicEventDetailView,
    PublicEventListView,
    PublicScheduleView,
)

admin_router = DefaultRouter()
admin_router.register('events', AdminEventViewSet, basename='admin-events')

urlpatterns = [
    path('events/', PublicEventListView.as_view(), name='public-events-list'),
    path('events/<slug:slug>/', PublicEventDetailView.as_view(), name='public-event-detail'),
    path('schedule/', PublicScheduleView.as_view(), name='public-schedule'),
    path('admin/coordinators/', AdminCoordinatorListView.as_view(), name='admin-coordinators-list'),
    path('admin/', include(admin_router.urls)),
]
