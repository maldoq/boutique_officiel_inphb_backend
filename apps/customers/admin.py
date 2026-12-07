"""Django Admin (secours technique) : profils clients en lecture, sans modification des consentements."""

from django.contrib import admin

from .models import CustomerAddress, CustomerProfile


@admin.register(CustomerProfile)
class CustomerProfileAdmin(admin.ModelAdmin):
    list_display = ["user", "marketing_consent", "default_pickup_point", "created_at"]
    list_filter = ["marketing_consent"]
    search_fields = ["user__email", "user__first_name", "user__last_name", "user__phone"]
    list_select_related = ["user", "default_pickup_point"]
    readonly_fields = [
        "user",
        "default_pickup_point",
        "marketing_consent",
        "marketing_consent_at",
        "notification_preferences",
        "created_at",
        "updated_at",
    ]

    def has_add_permission(self, request):
        return False  # un compte client se crée par l'inscription (mot de passe choisi par le client)


@admin.register(CustomerAddress)
class CustomerAddressAdmin(admin.ModelAdmin):
    list_display = ["label", "user", "kind", "city", "room_code", "is_default"]
    list_filter = ["kind"]
    search_fields = ["user__email", "label", "city", "district", "landmark"]
    list_select_related = ["user"]
    raw_id_fields = ["user"]
