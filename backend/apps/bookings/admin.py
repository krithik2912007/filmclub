from django.contrib import admin
from .models import Booking, BookingMember


class BookingMemberInline(admin.TabularInline):
    model = BookingMember
    extra = 0
    readonly_fields = ('full_name', 'email', 'phone', 'college', 'department', 'year_of_study', 'is_leader')


@admin.register(Booking)
class BookingAdmin(admin.ModelAdmin):
    list_display = (
        'booking_ref',
        'event',
        'leader',
        'booking_type',
        'amount_rupees',
        'status',
        'created_at',
    )
    list_filter = ('status', 'booking_type', 'event')
    search_fields = ('booking_ref', 'leader__email', 'team_name')
    readonly_fields = ('id', 'booking_ref', 'amount_paise', 'created_at', 'updated_at')
    inlines = [BookingMemberInline]
