from django.urls import path

from .views import AuditLogViewSet

urlpatterns = [
    path("audit/", AuditLogViewSet.as_view({"get": "list"}), name="admin-audit"),
    path("audit/options/", AuditLogViewSet.as_view({"get": "filter_options"}), name="admin-audit-options"),
]
