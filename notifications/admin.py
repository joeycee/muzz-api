from django.contrib import admin

from notifications.models import NotificationLog


@admin.register(NotificationLog)
class NotificationLogAdmin(admin.ModelAdmin):
    list_display = ("recipient", "subject", "template_name", "status", "created_at")
    list_filter = ("status", "template_name")
    search_fields = ("recipient", "subject", "error_message")
