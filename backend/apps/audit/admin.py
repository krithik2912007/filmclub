from django.contrib import admin
from .models import AuditLog


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'action', 'target_type', 'target_id', 'actor')
    list_filter = ('action', 'target_type')
    search_fields = ('target_id', 'reason', 'actor__email')
    readonly_fields = ('actor', 'action', 'target_type', 'target_id', 'reason', 'metadata', 'created_at')
