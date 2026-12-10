"""Tableau de bord, performance des boxes et exports (/api/v1/admin/dashboard/, analytics/, exports/).

Lecture des statistiques : analytics.view. Exports : analytics.export, plus la capacité de lecture
des données exportées (orders.view pour les commandes, qui contiennent des données personnelles ;
stock.view pour les mouvements de stock). Chaque export est tracé dans le journal d'audit.
"""

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from apps.accounts.capabilities import (
    ANALYTICS_EXPORT,
    ANALYTICS_VIEW,
    ORDERS_VIEW,
    STOCK_VIEW,
    user_capabilities,
)
from apps.audit.viewsets import AdminAPIView
from apps.inventory.filters import StockMovementFilter
from apps.inventory.models import StockMovement
from apps.orders.filters import AdminOrderFilter
from apps.orders.models import Order

from . import exports, selectors
from .serializers import BoxPerformanceParamsSerializer, PeriodParamsSerializer

TAGS = ["Admin — Statistiques"]
EXPORT_TAGS = ["Admin — Exports Excel / CSV"]
READ = {"GET": ANALYTICS_VIEW, "HEAD": ANALYTICS_VIEW, "OPTIONS": ANALYTICS_VIEW}
EXPORT = {"GET": ANALYTICS_EXPORT, "HEAD": ANALYTICS_EXPORT, "OPTIONS": ANALYTICS_EXPORT}
FILE_RESPONSE = {(200, exports.XLSX_TYPE): OpenApiTypes.BINARY, (200, "text/csv"): OpenApiTypes.BINARY}


def _query(name: str, description: str, type_=OpenApiTypes.STR) -> OpenApiParameter:
    return OpenApiParameter(name, type_, OpenApiParameter.QUERY, required=False, description=description)


_DATES = [
    _query("date_from", "AAAA-MM-JJ (incluse)", OpenApiTypes.DATE),
    _query("date_to", "AAAA-MM-JJ (incluse)", OpenApiTypes.DATE),
]
ORDER_EXPORT_PARAMS = [
    _query("status", "Statut de commande"),
    _query("payment_status", "Statut de paiement"),
    _query("channel", "web, android, ios"),
    _query("pickup_point", "Identifiant du point de retrait", OpenApiTypes.INT),
    _query("box", "Box source (au moins une ligne attribuée)", OpenApiTypes.INT),
    _query("search", "Référence, nom, téléphone ou code de retrait"),
    *_DATES,
]
STOCK_EXPORT_PARAMS = [
    _query("variant", "Identifiant de variante", OpenApiTypes.INT),
    _query("product", "Identifiant de produit", OpenApiTypes.INT),
    _query("reason", "Motif du mouvement"),
    *_DATES,
]


def _params(serializer_class, request):
    serializer = serializer_class(data=request.query_params)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


class DashboardSummaryView(AdminAPIView):
    required_capabilities = READ

    @extend_schema(
        tags=TAGS,
        summary="Synthèse du tableau de bord",
        parameters=[PeriodParamsSerializer],
        responses={200: OpenApiTypes.OBJECT},
    )
    def get(self, request):
        period = _params(PeriodParamsSerializer, request)["period"]
        return Response(selectors.dashboard_summary(period))


class BoxPerformanceView(AdminAPIView):
    required_capabilities = READ

    @extend_schema(
        tags=TAGS,
        summary="Performance des boxes (scans → commandes)",
        parameters=[BoxPerformanceParamsSerializer],
        responses={200: OpenApiTypes.OBJECT},
    )
    def get(self, request):
        params = _params(BoxPerformanceParamsSerializer, request)
        return Response(selectors.box_performance(params["period"], params["group_by"], params.get("box")))


# --- Exports Excel / CSV ------------------------------------------------------------------------------


class _ExportView(AdminAPIView):
    required_capabilities = EXPORT
    also_required: str | None = None  # capacité de lecture des données exportées
    export_name = ""

    def check_permissions(self, request):
        super().check_permissions(request)
        if self.also_required and self.also_required not in user_capabilities(request.user):
            raise PermissionDenied("Vous n'avez pas les droits nécessaires pour cette action.")

    def log_export(self, request):
        params = {key: value for key, value in request.query_params.items() if key != "page"}
        self.audit(f"export.{self.export_name}", request.user, {"filters": [None, params]})


class OrdersExportView(_ExportView):
    also_required = ORDERS_VIEW
    export_name = "orders"

    @extend_schema(
        tags=EXPORT_TAGS,
        summary="Commandes (mêmes filtres que la liste admin)",
        parameters=ORDER_EXPORT_PARAMS,
        responses={**FILE_RESPONSE, 400: OpenApiResponse(description="validation_error")},
    )
    def get(self, request, fmt="xlsx"):
        queryset = Order.objects.select_related("pickup_point").order_by("-created_at")
        filterset = AdminOrderFilter(request.query_params, queryset=queryset, request=request)
        if not filterset.is_valid():
            raise ValidationError(filterset.errors)
        self.log_export(request)
        return exports.orders_export(filterset.qs, fmt)


class BoxPerformanceExportView(_ExportView):
    export_name = "box_performance"

    @extend_schema(
        tags=EXPORT_TAGS,
        summary="Performance des boxes sur la période",
        parameters=[BoxPerformanceParamsSerializer],
        responses=FILE_RESPONSE,
    )
    def get(self, request, fmt="xlsx"):
        params = _params(BoxPerformanceParamsSerializer, request)
        self.log_export(request)
        return exports.box_performance_export(params["period"], params["group_by"], params.get("box"), fmt)


class ProductsExportView(_ExportView):
    export_name = "products"

    @extend_schema(
        tags=EXPORT_TAGS,
        summary="Ventes par produit sur la période",
        parameters=[PeriodParamsSerializer],
        responses=FILE_RESPONSE,
    )
    def get(self, request, fmt="xlsx"):
        period = _params(PeriodParamsSerializer, request)["period"]
        self.log_export(request)
        return exports.products_export(period, fmt)


class StockMovementsExportView(_ExportView):
    also_required = STOCK_VIEW
    export_name = "stock_movements"

    @extend_schema(
        tags=EXPORT_TAGS,
        summary="Mouvements de stock (filtres du journal des mouvements)",
        parameters=STOCK_EXPORT_PARAMS,
        responses=FILE_RESPONSE,
    )
    def get(self, request, fmt="xlsx"):
        filterset = StockMovementFilter(
            request.query_params, queryset=StockMovement.objects.all(), request=request
        )
        if not filterset.is_valid():
            raise ValidationError(filterset.errors)
        self.log_export(request)
        return exports.stock_movements_export(filterset.qs, fmt)
