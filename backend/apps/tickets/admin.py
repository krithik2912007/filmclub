from django.contrib import admin
from .models import CheckInLog, Ticket


@admin.register(Ticket)
class TicketAdmin(admin.ModelAdmin):
    list_display = ('ticket_code', 'booking', 'status', 'issued_at', 'checked_in_at', 'checked_in_by')
    list_filter = ('status',)
    search_fields = ('ticket_code', 'booking__booking_ref')
    readonly_fields = ('id', 'booking', 'ticket_code', 'nonce', 'token_hash', 'issued_at', 'checked_in_at', 'checked_in_by')


@admin.register(CheckInLog)
class CheckInLogAdmin(admin.ModelAdmin):
    list_display = ('outcome', 'scanned_ref', 'scanner', 'event_filter', 'created_at')
    list_filter = ('outcome', 'event_filter')
    search_fields = ('scanned_ref', 'details')
    readonly_fields = ('ticket', 'scanner', 'event_filter', 'scanned_ref', 'outcome', 'details', 'created_at')