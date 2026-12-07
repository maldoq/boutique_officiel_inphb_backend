from django.db.models import Count, OuterRef, Prefetch, QuerySet, Subquery, Sum, Value
from django.db.models.functions import Coalesce

from .choices import OrderStatus
from .models import Order, OrderItem, OrderStatusHistory, PickupPoint, ShipmentEvent


def active_pickup_points() -> QuerySet[PickupPoint]:
    return PickupPoint.objects.filter(is_active=True).order_by("position", "name", "id")


def admin_order_list_queryset() -> QuerySet[Order]:
    """Liste admin : nombre de requêtes constant (relations jointes, unités annotées)."""
    units = (
        OrderItem.objects.filter(order=OuterRef("pk"))
        .values("order")
        .annotate(total=Sum("quantity"))
        .values("total")
    )
    return (
        Order.objects.select_related("pickup_point", "source_box")
        .annotate(items_count=Coalesce(Subquery(units), Value(0)))
        .order_by("-created_at", "-public_reference")
    )


def admin_order_detail_queryset() -> QuerySet[Order]:
    return (
        admin_order_list_queryset()
        .select_related("collected_by", "cancelled_by", "shipment__zone")
        .prefetch_related(
            Prefetch(
                "items",
                queryset=OrderItem.objects.select_related("source_qr", "source_box", "product")
                .prefetch_related("product__images")
                .order_by("id"),
            ),
            Prefetch("shipment__events", queryset=ShipmentEvent.objects.select_related("created_by")),
            Prefetch(
                "status_history",
                queryset=OrderStatusHistory.objects.select_related("changed_by").order_by("created_at", "id"),
            ),
        )
    )


def status_counts(queryset: QuerySet[Order]) -> dict[str, int]:
    """Effectifs par statut (onglets de la liste), sur les commandes filtrées hors filtre de statut."""
    rows = dict(queryset.order_by().values_list("status").annotate(n=Count("id")))
    return {status: rows.get(status, 0) for status in OrderStatus.values}  # tous les onglets, 0 compris


def pickup_points_for_app_config(request) -> list[dict]:
    """Section « pickup_points » de GET /api/v1/app/config/ (branchée sans que core importe orders)."""
    return [
        {
            "id": point.pk,
            "code": point.code,
            "name": point.name,
            "address": point.address,
            "opening_hours": point.opening_hours,
        }
        for point in active_pickup_points()
    ]


def payment_methods_for_app_config(request) -> list[dict]:
    """Section « payment.methods » de GET /api/v1/app/config/ : moyens proposés à la commande.

    online = faux tant que l'opérateur n'est pas connecté (aucune demande de paiement n'est envoyée).
    """
    from .choices import MOBILE_MONEY_METHODS, PaymentMethod

    return [
        {
            "id": method.value,
            "label": method.label,
            "kind": "mobile_money" if method in MOBILE_MONEY_METHODS else "on_pickup",
            "online": False,
        }
        for method in PaymentMethod
    ]
