from django.urls import path, register_converter

from apps.analytics.views import (
    BoxPerformanceExportView,
    BoxPerformanceView,
    DashboardSummaryView,
    OrdersExportView,
    ProductsExportView,
    StockMovementsExportView,
)


class ExportFormatConverter:
    """Extension du fichier exporté : « xlsx » (Excel, par défaut dans l'administration) ou « csv »."""

    regex = "xlsx|csv"

    def to_python(self, value):
        return value

    def to_url(self, value):
        return value


register_converter(ExportFormatConverter, "fmt")

urlpatterns = [
    path("dashboard/summary/", DashboardSummaryView.as_view(), name="admin-dashboard-summary"),
    path("analytics/box-performance/", BoxPerformanceView.as_view(), name="admin-box-performance"),
    path("exports/orders.<fmt:fmt>", OrdersExportView.as_view(), name="admin-export-orders"),
    path("exports/box-performance.<fmt:fmt>", BoxPerformanceExportView.as_view(), name="admin-export-boxes"),
    path("exports/products.<fmt:fmt>", ProductsExportView.as_view(), name="admin-export-products"),
    path("exports/stock-movements.<fmt:fmt>", StockMovementsExportView.as_view(), name="admin-export-stock"),
]
