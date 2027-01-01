from django.contrib.auth import get_user_model
from django.db.models import ProtectedError, Q
from rest_framework import generics, status, viewsets
from rest_framework.exceptions import PermissionDenied
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.audit.services import log_audit_event
from apps.bookings.services import annotate_event_occupancy
from common.permissions import IsEventAdmin, IsSuperOrTechAdmin, is_coordinator_only
from common.throttling import ResilientScopedRateThrottle

from .models import Event, FestivalSiteSettings
from .serializers import (
    EventAdminSerializer,
    EventPublicListSerializer,
    EventPublicSerializer,
    FestivalSiteSettingsSerializer,
)

User = get_user_model()
PUBLIC_BROWSER_CACHE_CONTROL = 'private, max-age=15, stale-while-revalidate=30'


class PublicEventListView(generics.ListAPIView):
    """Public catalogue of published events ordered for the Blu-ray carousel."""

    permission_classes = [AllowAny]
    serializer_class = EventPublicListSerializer
    pagination_class = None

    def get_queryset(self):
        return (
            annotate_event_occupancy(
                Event.objects.filter(is_published=True).prefetch_related('assigned_coordinators'),
                include_pending=False,
            )
            .order_by('display_order', 'id')
        )

    def finalize_response(self, request, response, *args, **kwargs):
        resp = super().finalize_response(request, response, *args, **kwargs)
        if resp.status_code == 200:
            resp['Cache-Control'] = PUBLIC_BROWSER_CACHE_CONTROL
        return resp


class PublicEventDetailView(generics.RetrieveAPIView):
    """Retrieve a single published event by slug."""

    permission_classes = [AllowAny]
    serializer_class = EventPublicSerializer
    lookup_field = 'slug'

    def get_queryset(self):
        return annotate_event_occupancy(
            Event.objects.filter(is_published=True).prefetch_related('assigned_coordinators'),
            include_pending=False,
        )

    def finalize_response(self, request, response, *args, **kwargs):
        resp = super().finalize_response(request, response, *args, **kwargs)
        if resp.status_code == 200:
            resp['Cache-Control'] = PUBLIC_BROWSER_CACHE_CONTROL
        return resp


class PublicScheduleView(APIView):
    """Public schedule listing only confirmed, published schedule slots."""

    permission_classes = [AllowAny]

    def get(self, request):
        published_slots = (
            annotate_event_occupancy(
                Event.objects.filter(
                    is_published=True,
                    is_schedule_published=True,
                )
                .exclude(day=Event.FestivalDay.UNSCHEDULED)
                .prefetch_related('assigned_coordinators'),
                include_pending=False,
            )
            .order_by('day', 'start_at', 'display_order')
        )

        pending_events = (
            annotate_event_occupancy(
                Event.objects.filter(
                    is_published=True,
                    is_schedule_published=False,
                )
                .prefetch_related('assigned_coordinators'),
                include_pending=False,
            )
            .order_by('display_order', 'id')
        )

        serializer_ctx = {'request': request}
        response = Response({
            'scheduled': EventPublicListSerializer(published_slots, many=True, context=serializer_ctx).data,
            'pending_confirmation': EventPublicListSerializer(pending_events, many=True, context=serializer_ctx).data,
        })
        response['Cache-Control'] = PUBLIC_BROWSER_CACHE_CONTROL
        return response


class PublicSiteSettingsView(APIView):
    """Public site-wide responsive homepage background URLs."""

    permission_classes = [AllowAny]

    def get(self, request):
        settings_obj = FestivalSiteSettings.get_solo()
        serializer = FestivalSiteSettingsSerializer(settings_obj, context={'request': request})
        response = Response(serializer.data)
        response['Cache-Control'] = PUBLIC_BROWSER_CACHE_CONTROL
        return response


class AdminSiteSettingsView(APIView):
    """Admin-only (Super/Tech Admin) management of responsive homepage background images."""

    permission_classes = [IsSuperOrTechAdmin]
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    throttle_classes = [ResilientScopedRateThrottle]
    throttle_scope = 'admin_write'

    def get(self, request):
        settings_obj = FestivalSiteSettings.get_solo()
        serializer = FestivalSiteSettingsSerializer(settings_obj, context={'request': request})
        return Response(serializer.data)

    def patch(self, request):
        settings_obj = FestivalSiteSettings.get_solo()
        serializer = FestivalSiteSettingsSerializer(
            settings_obj,
            data=request.data,
            partial=True,
            context={'request': request},
        )
        serializer.is_valid(raise_exception=True)
        updated = serializer.save()
        log_audit_event(
            actor=request.user,
            action='SITE_SETTINGS_UPDATED',
            target_type='FestivalSiteSettings',
            target_id=str(updated.pk),
            metadata={
                'has_desktop_bg': bool(updated.homepage_bg_desktop),
                'has_mobile_bg': bool(updated.homepage_bg_mobile),
            },
        )
        return Response(
            FestivalSiteSettingsSerializer(updated, context={'request': request}).data,
            status=status.HTTP_200_OK,
        )


class AdminCoordinatorListView(APIView):
    """Return active EVENT_COORDINATOR users for Super/Tech Admin assignment dropdowns."""

    permission_classes = [IsSuperOrTechAdmin]

    def get(self, request):
        q = (request.query_params.get('q') or '').strip()
        qs = User.objects.filter(role='EVENT_COORDINATOR', is_active=True).order_by('full_name', 'email')
        if q:
            qs = qs.filter(Q(full_name__icontains=q) | Q(email__icontains=q))
        return Response([
            {
                'id': u.id,
                'full_name': u.full_name or u.email,
                'email': u.email,
            }
            for u in qs[:100]
        ])


class AdminEventViewSet(viewsets.ModelViewSet):
    """Admin CRUD API for dynamically creating and managing festival events & disc images."""

    serializer_class = EventAdminSerializer
    permission_classes = [IsEventAdmin]
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    throttle_classes = [ResilientScopedRateThrottle]
    throttle_scope = 'admin_write'
    pagination_class = None

    def get_queryset(self):
        qs = annotate_event_occupancy(
            Event.objects.prefetch_related('assigned_coordinators')
        ).order_by('display_order', 'id')
        if is_coordinator_only(self.request.user):
            qs = qs.filter(assigned_coordinators=self.request.user)
        return qs

    def perform_create(self, serializer):
        if is_coordinator_only(self.request.user):
            raise PermissionDenied('Event coordinators cannot create new festival events.')
        event = serializer.save()
        log_audit_event(
            actor=self.request.user,
            action='EVENT_CREATED',
            target_type='Event',
            target_id=event.id,
            metadata={'slug': event.slug, 'fee_paise': event.fee_paise, 'mode': event.registration_mode},
        )

    def perform_update(self, serializer):
        event = serializer.save()
        log_audit_event(
            actor=self.request.user,
            action='EVENT_UPDATED',
            target_type='Event',
            target_id=event.id,
            metadata={
                'slug': event.slug,
                'fee_paise': event.fee_paise,
                'capacity': event.capacity,
                'is_published': event.is_published,
                'is_registration_open': event.is_registration_open,
                'assigned_coordinator_ids': list(event.assigned_coordinators.values_list('id', flat=True)),
            },
        )

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        event_id = instance.id
        slug = instance.slug
        try:
            response = super().destroy(request, *args, **kwargs)
        except ProtectedError:
            return Response(
                {
                    'detail': (
                        'Cannot delete an event with existing bookings. '
                        'Unpublish it or close registrations instead.'
                    )
                },
                status=status.HTTP_409_CONFLICT,
            )
        if response.status_code == status.HTTP_204_NO_CONTENT:
            log_audit_event(
                actor=request.user,
                action='EVENT_DELETED',
                target_type='Event',
                target_id=event_id,
                metadata={'slug': slug},
            )
        return response
