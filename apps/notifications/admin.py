from django.contrib import admin

from .models import Notification


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ("title", "user", "kind", "level", "created_at", "read_at")
    list_filter = ("kind", "level")
    search_fields = ("title", "body", "user__username")
