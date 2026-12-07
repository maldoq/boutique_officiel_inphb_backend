"""Statistiques du tableau de bord et des boxes (cahier des charges §6 et §10).

Règles communes :
- Période en dates incluses, au fuseau de la boutique (Africa/Abidjan).
- « Valeur des commandes » = commandes NON annulées. Ce n'est pas du chiffre d'affaires : le
  « CA encaissé » ne compte que les commandes payées (0 tant que le paiement n'est pas connecté, D05).
- L'attribution à une box se lit sur les LIGNES de commande (R09), jamais sur un raccourci.
- Une valeur non mesurable vaut None (affichée « — »), jamais 0.
"""

from dataclasses import dataclass
from datetime import date, timedelta

from django.db.models import Count, Q, QuerySet, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone

from apps.boxes.models import Box, QRCode
from apps.catalog.models import Product
from apps.inventory.selectors import low_stock_variants, out_of_stock_variants
from apps.orders.choices import OrderStatus, PaymentStatus
from apps.orders.models import Order, OrderItem
from apps.tracking.choices import EventType
from apps.tracking.models import TrackingEvent

DEFAULT_PERIOD_DAYS = 30
MAX_PERIOD_DAYS = 366
TOP_LIMIT = 5


@dataclass(frozen=True)
class Period:
    date_from: date
    date_to: date

    @classmethod
    def default(cls) -> "Period":
        today = timezone.localdate()
        return cls(today - timedelta(days=DEFAULT_PERIOD_DAYS - 1), today)

    def as_dict(self) -> dict:
        return {"date_from": self.date_from.isoformat(), "date_to": self.date_to.isoformat()}


def rate(numerator: int | None, denominator: int | None) -> float | None:
    """Taux arrondi à 4 décimales ; None si le dénominateur est nul (non mesurable)."""
    if not denominator or numerator is None:
        return None
    return round(numerator / denominator, 4)


# --- Jeux de données de base ------------------------------------------------------------------


def orders_in(period: Period) -> QuerySet[Order]:
    return Order.objects.filter(created_at__date__gte=period.date_from, created_at__date__lte=period.date_to)


def live_orders_in(period: Period) -> QuerySet[Order]:
    """Commandes non annulées de la période (base de la « valeur des commandes »)."""
    return orders_in(period).exclude(status=OrderStatus.CANCELLED)


def live_items_in(period: Period) -> QuerySet[OrderItem]:
    return OrderItem.objects.filter(
        order__created_at__date__gte=period.date_from,
        order__created_at__date__lte=period.date_to,
    ).exclude(order__status=OrderStatus.CANCELLED)


def events_in(period: Period) -> QuerySet[TrackingEvent]:
    return TrackingEvent.objects.filter(
        occurred_at__date__gte=period.date_from, occurred_at__date__lte=period.date_to
    )


# --- Synthèse du tableau de bord --------------------------------------------------------------

SUMMARY_DEFINITIONS = {
    "orders_count": "Commandes non annulées créées sur la période.",
    "order_value_xof": (
        "Somme des totaux des commandes non annulées. Ce n'est pas du chiffre d'affaires encaissé."
    ),
    "paid_revenue_xof": (
        "Même somme limitée aux commandes payées (0 tant que le paiement n'est pas connecté)."
    ),
    "average_order_value_xof": "Panier moyen : valeur des commandes ÷ nombre de commandes (— si aucune).",
    "orders_by_status": "Toutes les commandes de la période, annulées comprises, par statut actuel.",
    "cart_abandonment_rate": (
        "Visiteurs ayant ajouté au panier sans passer commande sur la période ÷ visiteurs ayant ajouté "
        "au panier (— si aucun). Mesure anonyme, approximative (un visiteur = un identifiant de visite)."
    ),
    "funnel": "Visiteurs anonymes distincts à chaque étape du tunnel sur la période.",
}


def _funnel(period: Period) -> dict:
    rows = (
        events_in(period)
        .values("event_type")
        .annotate(visitors=Count("visitor_id", distinct=True))
        .order_by()
    )
    visitors = {row["event_type"]: row["visitors"] for row in rows}
    return {
        "scans": visitors.get(EventType.QR_SCAN, 0),
        "product_views": visitors.get(EventType.PRODUCT_VIEW, 0),
        "add_to_cart": visitors.get(EventType.ADD_TO_CART, 0),
        "checkout_started": visitors.get(EventType.CHECKOUT_STARTED, 0),
        "orders": visitors.get(EventType.ORDER_CREATED, 0),
    }


def _cart_abandonment_rate(period: Period) -> float | None:
    events = events_in(period)
    carts = set(events.filter(event_type=EventType.ADD_TO_CART).values_list("visitor_id", flat=True))
    if not carts:
        return None
    ordered = set(
        events.filter(event_type=EventType.ORDER_CREATED, visitor_id__in=carts).values_list(
            "visitor_id", flat=True
        )
    )
    ordered |= set(live_orders_in(period).filter(visitor_id__in=carts).values_list("visitor_id", flat=True))
    return rate(len(carts - ordered), len(carts))


def top_products_sold(period: Period, limit: int | None = TOP_LIMIT) -> list[dict]:
    rows = (
        live_items_in(period)
        .values("product_id", "product__name")
        .annotate(units=Sum("quantity"), value_xof=Sum("line_total_xof"))
        .order_by("-units", "-value_xof", "product__name")
    )
    if limit:
        rows = rows[:limit]
    return [
        {
            "product_id": row["product_id"],
            "name": row["product__name"],
            "units": row["units"],
            "value_xof": row["value_xof"],
        }
        for row in rows
    ]


def top_products_viewed(period: Period, limit: int | None = TOP_LIMIT) -> list[dict]:
    rows = (
        events_in(period)
        .filter(event_type=EventType.PRODUCT_VIEW, product__isnull=False)
        .values("product_id", "product__name")
        .annotate(views=Count("id"))
        .order_by("-views", "product__name")
    )
    if limit:
        rows = rows[:limit]
    return [{"product_id": r["product_id"], "name": r["product__name"], "views": r["views"]} for r in rows]


def daily_series(period: Period) -> list[dict]:
    """Commandes non annulées et leur valeur, jour par jour (jours sans commande inclus, à 0)."""
    rows = {
        row["day"]: row
        for row in live_orders_in(period)
        .annotate(day=TruncDate("created_at", tzinfo=timezone.get_current_timezone()))
        .values("day")
        .annotate(orders=Count("id"), value_xof=Sum("total_xof"))
        .order_by()
    }
    days = (period.date_to - period.date_from).days + 1
    series = []
    for offset in range(days):
        day = period.date_from + timedelta(days=offset)
        row = rows.get(day, {})
        series.append(
            {"date": day.isoformat(), "orders": row.get("orders", 0), "value_xof": row.get("value_xof") or 0}
        )
    return series


def dashboard_summary(period: Period) -> dict:
    live = live_orders_in(period)
    totals = live.aggregate(
        count=Count("id"),
        value=Sum("total_xof"),
        discounts=Sum("discount_xof"),
        paid=Sum("total_xof", filter=Q(payment_status=PaymentStatus.PAID)),
        promo=Count("id", filter=Q(discount_xof__gt=0)),
    )
    count, value = totals["count"], totals["value"] or 0

    by_status = dict(orders_in(period).values_list("status").annotate(n=Count("id")).order_by())
    by_category = (
        live_items_in(period)
        .values("product__category__name")
        .annotate(value_xof=Sum("line_total_xof"), units=Sum("quantity"))
        .order_by("-value_xof", "product__category__name")
    )
    by_pickup = (
        live.filter(pickup_point__isnull=False)
        .values("pickup_point__name")
        .annotate(orders=Count("id"), value_xof=Sum("total_xof"))
        .order_by("-orders", "pickup_point__name")
    )
    by_payment = (
        live.filter(payment_status=PaymentStatus.PAID)
        .values("payment_status")
        .annotate(value_xof=Sum("total_xof"))
        .order_by()
    )  # mode de paiement : à brancher avec l'app payments (aucun paiement encaissé au MVP)

    return {
        "period": period.as_dict(),
        "definitions": SUMMARY_DEFINITIONS,
        "orders_count": count,
        "order_value_xof": value,
        "paid_revenue_xof": totals["paid"] or 0,
        "discounts_xof": totals["discounts"] or 0,
        "promo_orders_count": totals["promo"],
        "average_order_value_xof": round(value / count) if count else None,
        "orders_by_status": [
            {"status": status, "label": label, "count": by_status.get(status, 0)}
            for status, label in OrderStatus.choices
        ],
        "orders_to_prepare": by_status.get(OrderStatus.PENDING, 0) + by_status.get(OrderStatus.PREPARING, 0),
        "orders_ready": by_status.get(OrderStatus.READY_FOR_PICKUP, 0),
        "orders_collected": by_status.get(OrderStatus.COLLECTED, 0),
        "low_stock_variants": low_stock_variants().filter(product__is_coming_soon=False).count(),
        "out_of_stock_variants": out_of_stock_variants().filter(product__is_coming_soon=False).count(),
        "scans": events_in(period).filter(event_type=EventType.QR_SCAN).count(),
        "cart_abandonment_rate": _cart_abandonment_rate(period),
        "funnel": _funnel(period),
        "daily": daily_series(period),
        "top_products_sold": top_products_sold(period),
        "top_products_viewed": top_products_viewed(period),
        "sales_by_category": [
            {
                "category": row["product__category__name"] or "Sans catégorie",
                "value_xof": row["value_xof"],
                "units": row["units"],
            }
            for row in by_category
        ],
        "sales_by_pickup_point": [
            {
                "pickup_point": row["pickup_point__name"],
                "orders": row["orders"],
                "value_xof": row["value_xof"],
            }
            for row in by_pickup
        ],
        "sales_by_payment_method": [
            {"method": PaymentStatus(row["payment_status"]).label, "value_xof": row["value_xof"]}
            for row in by_payment
        ],
    }


# --- Performance des boxes ---------------------------------------------------------------------

BOX_DEFINITIONS = {
    "scans": "Événements qr_scan des QR de la box sur la période.",
    "unique_visitors": "Identifiants de visite anonymes distincts ayant scanné un QR de la box.",
    "product_views": "Consultations de produit attribuées à la box (visiteur arrivé par un de ses QR).",
    "add_to_cart": "Ajouts au panier attribués à la box.",
    "orders_attributed": "Commandes non annulées ayant au moins une ligne attribuée à la box.",
    "units_attributed": "Unités des lignes attribuées à la box.",
    "order_value_attributed_xof": (
        "Somme des lignes de commandes non annulées attribuées à la box. Ce n'est pas du chiffre "
        "d'affaires encaissé."
    ),
    "paid_revenue_xof": (
        "Même somme limitée aux commandes payées (0 tant que le paiement n'est pas connecté)."
    ),
    "scan_to_view": "Visiteurs ayant consulté le produit ÷ visiteurs ayant scanné (— si aucun scan).",
    "view_to_cart": "Visiteurs ayant ajouté au panier ÷ visiteurs ayant consulté (— si aucune vue).",
    "scan_to_order": "Commandes attribuées ÷ visiteurs uniques ayant scanné (— si aucun visiteur).",
}

_EMPTY = {
    "scans": 0,
    "unique_visitors": 0,
    "product_views": 0,
    "add_to_cart": 0,
    "orders_attributed": 0,
    "units_attributed": 0,
    "order_value_attributed_xof": 0,
    "paid_revenue_xof": 0,
}


def _event_metrics() -> dict:
    return {
        "scans": Count("id", filter=Q(event_type=EventType.QR_SCAN)),
        "unique_visitors": Count("visitor_id", distinct=True, filter=Q(event_type=EventType.QR_SCAN)),
        "product_views": Count("id", filter=Q(event_type=EventType.PRODUCT_VIEW)),
        "view_visitors": Count("visitor_id", distinct=True, filter=Q(event_type=EventType.PRODUCT_VIEW)),
        "add_to_cart": Count("id", filter=Q(event_type=EventType.ADD_TO_CART)),
        "cart_visitors": Count("visitor_id", distinct=True, filter=Q(event_type=EventType.ADD_TO_CART)),
    }


def _order_metrics() -> dict:
    return {
        "orders_attributed": Count("order_id", distinct=True),
        "units_attributed": Sum("quantity"),
        "order_value_attributed_xof": Sum("line_total_xof"),
        "paid_revenue_xof": Sum("line_total_xof", filter=Q(order__payment_status=PaymentStatus.PAID)),
    }


def _grouped(queryset: QuerySet, keys: list[str], metrics: dict) -> dict[tuple, dict]:
    """Indicateurs par clé ; sans clé, un seul total sous la clé ()."""
    if not keys:
        return {(): queryset.aggregate(**metrics)}
    rows = queryset.values(*keys).annotate(**metrics).order_by()
    return {tuple(row[k] for k in keys): row for row in rows}


def _event_stats(events: QuerySet[TrackingEvent], keys: list[str]) -> dict[tuple, dict]:
    return _grouped(events.filter(box__isnull=False), keys, _event_metrics())


def _order_stats(items: QuerySet[OrderItem], keys: list[str]) -> dict[tuple, dict]:
    return _grouped(items.filter(source_box__isnull=False), keys, _order_metrics())


def _row(stats_events: dict | None, stats_orders: dict | None) -> dict:
    row = dict(_EMPTY)
    ev, od = stats_events or {}, stats_orders or {}
    for name in ("scans", "unique_visitors", "product_views", "add_to_cart"):
        row[name] = ev.get(name) or 0
    for name in ("orders_attributed", "units_attributed", "order_value_attributed_xof", "paid_revenue_xof"):
        row[name] = od.get(name) or 0
    row["rates"] = {
        "scan_to_view": rate(ev.get("view_visitors") or 0, row["unique_visitors"]),
        "view_to_cart": rate(ev.get("cart_visitors") or 0, ev.get("view_visitors") or 0),
        "scan_to_order": rate(row["orders_attributed"], row["unique_visitors"]),
    }
    return row


def box_performance(period: Period, group_by: str = "box", box_id: int | None = None) -> dict:
    """Indicateurs BOX → SCANS → VISITES → PANIERS → COMMANDES → VALEUR, par box ou par box et produit."""
    events = events_in(period)
    items = live_items_in(period)
    boxes = Box.objects.order_by("code")
    if box_id:
        boxes = boxes.filter(pk=box_id)
        events = events.filter(box_id=box_id)
        items = items.filter(source_box_id=box_id)
    box_map = {box.pk: box for box in boxes}

    if group_by == "box_product":
        ev = _event_stats(events, ["box_id", "product_id"])
        od = _order_stats(items, ["source_box_id", "product_id"])
        keys = set(QRCode.objects.filter(box_id__in=box_map).values_list("box_id", "product_id").distinct())
        keys |= {k for k in ev if k[1] is not None} | set(od)
        keys = {k for k in keys if k[0] in box_map}
        products = Product.objects.in_bulk({k[1] for k in keys})
        ordered = sorted(
            keys, key=lambda k: (box_map[k[0]].code, products[k[1]].name if k[1] in products else "")
        )
        results = []
        for box_pk, product_pk in ordered:
            box, product = box_map[box_pk], products.get(product_pk)
            results.append(
                {
                    "box": {"id": box.pk, "code": box.code, "label": box.label},
                    "product": (
                        {"id": product.pk, "name": product.name, "slug": product.slug} if product else None
                    ),
                    **_row(ev.get((box_pk, product_pk)), od.get((box_pk, product_pk))),
                }
            )
    else:
        ev = _event_stats(events, ["box_id"])
        od = _order_stats(items, ["source_box_id"])
        results = [
            {
                "box": {"id": box.pk, "code": box.code, "label": box.label},
                **_row(ev.get((box.pk,)), od.get((box.pk,))),
            }
            for box in box_map.values()
        ]

    # Totaux : visiteurs et commandes dédoublonnés sur l'ensemble des boxes (pas une somme de lignes).
    total_ev = _event_stats(events, [])[()] if box_map else {}
    total_od = _order_stats(items, [])[()] if box_map else {}
    totals = _row(total_ev, total_od)
    return {
        "period": period.as_dict(),
        "group_by": group_by,
        "definitions": BOX_DEFINITIONS,
        "results": results,
        "totals": totals,
    }
