from django.contrib import admin
from .models import Event, FestivalSiteSettings


@admin.register(Event)
class EventAdmin(admin.ModelAdmin):
    list_display = (
        'display_order',
        'official_name',
        'registration_mode',
        'fee_rupees',
        'capacity',
        'day',
        'is_schedule_published',
        'is_published',
        'is_registration_open',
    )
    list_filter = ('registration_mode', 'day', 'is_published', 'is_schedule_published', 'is_registration_open')
    search_fields = ('official_name', 'slug', 'venue', 'category')
    prepopulated_fields = {'slug': ('official_name',)}
    filter_horizontal = ('assigned_coordinators',)
    ordering = ('display_order', 'id')


@admin.register(FestivalSiteSettings)
class FestivalSiteSettingsAdmin(admin.ModelAdmin):
    list_display = ('singleton_key', 'updated_by', 'updated_at')
    readonly_fields = ('singleton_key', 'updated_at')
