from django.contrib import admin

from .models import ProductReview


@admin.register(ProductReview)
class ProductReviewAdmin(admin.ModelAdmin):
    list_display = ("product", "customer", "rating", "status", "verified_purchase", "created_at")
    list_filter = ("status", "rating", "verified_purchase")
    search_fields = ("comment", "product__name", "customer__email")
    raw_id_fields = ("product", "customer", "moderated_by")
