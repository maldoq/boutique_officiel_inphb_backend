from django.urls import path

from apps.analytics.views import (
    BoxPerformanceExportView,
    BoxPerformanceView,
    DashboardSummaryView,
    OrdersExportView,
    ProductsExportView,
    StockMovementsExportView,
)

urlpatterns = [
    path("dashboard/summary/", DashboardSummaryView.as_view(), name="admin-dashboard-summary"),
    path("analytics/box-performance/", BoxPerformanceView.as_view(), name="admin-box-performance"),
    path("exports/orders.csv", OrdersExportView.as_view(), name="admin-export-orders"),
    path("exports/box-performance.csv", BoxPerformanceExportView.as_view(), name="admin-export-boxes"),
    path("exports/products.csv", ProductsExportView.as_view(), name="admin-export-products"),
    path("exports/stock-movements.csv", StockMovementsExportView.as_view(), name="admin-export-stock"),
]
