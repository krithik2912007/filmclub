from django.contrib import admin
from .models import EmailOutbox


@admin.register(EmailOutbox)
class EmailOutboxAdmin(admin.ModelAdmin):
    list_display = ('template_key', 'recipient_email', 'status', 'attempts', 'sent_at', 'created_at')
    list_filter = ('status', 'template_key')
    search_fields = ('recipient_email', 'subject', 'provider_message_id')
    readonly_fields = ('id', 'attempts', 'provider_message_id', 'sent_at', 'created_at', 'updated_at')