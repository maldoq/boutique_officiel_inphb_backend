from django.contrib import admin

from .models import PushMessage, PushSubscription, ReminderRun


@admin.register(PushSubscription)
class PushSubscriptionAdmin(admin.ModelAdmin):
    list_display = ["user", "device_label", "is_active", "last_success_at", "failure_count", "created_at"]
    list_filter = ["is_active"]
    search_fields = ["user__email"]
    readonly_fields = ["endpoint", "p256dh", "auth", "user_agent", "created_at", "updated_at"]


@admin.register(PushMessage)
class PushMessageAdmin(admin.ModelAdmin):
    list_display = ["title", "kind", "created_at", "sent_at", "delivered", "attempts"]
    list_filter = ["kind"]
    readonly_fields = [f.name for f in PushMessage._meta.fields]


@admin.register(ReminderRun)
class ReminderRunAdmin(admin.ModelAdmin):
    list_display = ["day", "slot", "ran_at", "message"]
