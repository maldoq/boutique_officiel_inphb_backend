"""Routes d'administration /api/v1/admin/ : chaque app ajoute ici son urls/admin.py au fil des étapes."""

from django.urls import include, path

urlpatterns = [
    path("", include("apps.accounts.urls.admin")),
    path("", include("apps.catalog.urls.admin")),
    path("", include("apps.inventory.urls.admin")),
    path("", include("apps.boxes.urls.admin")),
    path("", include("apps.tracking.urls.admin")),
    path("", include("apps.orders.urls.admin")),
    path("", include("apps.analytics.urls.admin")),
    path("", include("apps.customers.urls_admin")),
    path("", include("apps.reviews.urls_admin")),
    path("", include("apps.couriers.urls")),
    path("", include("apps.notifications.urls")),
]
