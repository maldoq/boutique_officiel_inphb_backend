from django.contrib import admin

from .models import Courier, CourierAssignment


@admin.register(Courier)
class CourierAdmin(admin.ModelAdmin):
    list_display = ["__str__", "kind", "profile_type", "phone", "is_active", "is_available", "active_until"]
    list_filter = ["kind", "profile_type", "is_active", "is_available"]
    search_fields = ["user__email", "user__first_name", "user__last_name", "phone", "company_name"]
    filter_horizontal = ["zones"]
    raw_id_fields = ["user"]


@admin.register(CourierAssignment)
class CourierAssignmentAdmin(admin.ModelAdmin):
    list_display = [
        "shipment",
        "courier",
        "mode",
        "assigned_at",
        "picked_up_at",
        "completed_at",
        "released_at",
    ]
    list_filter = ["mode"]
    raw_id_fields = ["shipment", "courier", "assigned_by"]
