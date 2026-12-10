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

from django.db.models import BigIntegerField, Case, Count, F, Q, QuerySet, Sum, Value, When
from django.db.models.functions import TruncDate
from django.utils import timezone

from apps.boxes.models import Box, QRCode
from apps.catalog.models import Product
from apps.customers.models import CustomerProfile
from apps.inventory.selectors import low_stock_variants, out_of_stock_variants
from apps.orders.choices import INTERNAL_AFFILIATIONS, CustomerAffiliation, OrderStatus, PaymentStatus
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
    "qr": "Scans des QR des vitrines, visiteurs distincts et commandes passées après un scan.",
    "customers": (
        "Comptes clients actifs par profil (étudiant, personnel, externe) : total à ce jour, inscrits de la "
        "période, et commandes non annulées de la période selon le profil déclaré."
    ),
}


def scans_in(period: Period) -> QuerySet[TrackingEvent]:
    return TrackingEvent.objects.filter(
        event_type=EventType.QR_SCAN,
        occurred_at__date__gte=period.date_from,
        occurred_at__date__lte=period.date_to,
    )


def _qr_summary(period: Period) -> dict:
    scans = scans_in(period).aggregate(**_scan_metrics())
    orders = (
        live_items_in(period)
        .filter(source_box__isnull=False)
        .aggregate(orders=Count("order_id", distinct=True))["orders"]
    )
    return {**scans, "orders_attributed": orders}


def customer_metrics(period: Period) -> dict:
    """Répartition des clients : étudiants, personnel (internes) et externes."""
    accounts = CustomerProfile.objects.filter(user__is_active=True, user__is_staff=False)
    joined = Q(created_at__date__gte=period.date_from, created_at__date__lte=period.date_to)
    counts = {
        row["affiliation"]: row
        for row in accounts.values("affiliation")
        .annotate(total=Count("id"), new=Count("id", filter=joined))
        .order_by()
    }
    orders = {
        row["customer_affiliation"]: row
        for row in live_orders_in(period)
        .values("customer_affiliation")
        .annotate(orders=Count("id"), value_xof=Sum("total_xof"))
        .order_by()
    }

    def row(code: str, label: str) -> dict:
        return {
            "affiliation": code,
            "label": label,
            "internal": code in INTERNAL_AFFILIATIONS,
            "total": counts.get(code, {}).get("total", 0),
            "new": counts.get(code, {}).get("new", 0),
            "orders": orders.get(code, {}).get("orders", 0),
            "value_xof": orders.get(code, {}).get("value_xof") or 0,
        }

    rows = [row(code, label) for code, label in CustomerAffiliation.choices]
    return {
        "total": sum(r["total"] for r in rows),
        "new": sum(r["new"] for r in rows),
        "internal": sum(r["total"] for r in rows if r["internal"]),
        "external": sum(r["total"] for r in rows if not r["internal"]),
        "by_affiliation": rows,
        # Commandes sans profil déclaré (invités, commandes anciennes).
        "orders_without_affiliation": orders.get("", {}).get("orders", 0),
    }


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
        "qr": _qr_summary(period),
        "customers": customer_metrics(period),
        "daily": daily_series(period),
        "top_products_sold": top_products_sold(period),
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
    "scans": "Tous les scans des QR de la box sur la période (box et articles).",
    "unique_visitors": "Identifiants de visite anonymes distincts ayant scanné un QR de la box.",
    "box_scans": "Scans du QR de la box elle-même (ouvre la boutique).",
    "product_scans": "Scans des QR des articles exposés (ouvrent leur fiche).",
    "orders_attributed": "Commandes non annulées ayant au moins une ligne attribuée à la box.",
    "units_attributed": "Unités des lignes attribuées à la box.",
    "order_value_attributed_xof": (
        "Somme des lignes de commandes non annulées attribuées à la box. Ce n'est pas du chiffre "
        "d'affaires encaissé."
    ),
    "paid_revenue_xof": (
        "Même somme limitée aux commandes payées (0 tant que le paiement n'est pas connecté)."
    ),
    "scan_to_order": "Commandes attribuées ÷ visiteurs uniques ayant scanné (— si aucun visiteur).",
}

_EMPTY = {
    "scans": 0,
    "box_scans": 0,
    "product_scans": 0,
    "unique_visitors": 0,
    "orders_attributed": 0,
    "units_attributed": 0,
    "order_value_attributed_xof": 0,
    "paid_revenue_xof": 0,
}


def _scan_metrics() -> dict:
    return {
        "scans": Count("id"),
        "box_scans": Count("id", filter=Q(qr__product__isnull=True, qr__isnull=False)),
        "product_scans": Count("id", filter=Q(qr__product__isnull=False)),
        "unique_visitors": Count("visitor_id", distinct=True),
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
    return _grouped(events.filter(box__isnull=False), keys, _scan_metrics())


def _order_stats(items: QuerySet[OrderItem], keys: list[str]) -> dict[tuple, dict]:
    return _grouped(items.filter(source_box__isnull=False), keys, _order_metrics())


def _row(stats_events: dict | None, stats_orders: dict | None) -> dict:
    row = dict(_EMPTY)
    ev, od = stats_events or {}, stats_orders or {}
    for name in ("scans", "box_scans", "product_scans", "unique_visitors"):
        row[name] = ev.get(name) or 0
    for name in ("orders_attributed", "units_attributed", "order_value_attributed_xof", "paid_revenue_xof"):
        row[name] = od.get(name) or 0
    row["rates"] = {"scan_to_order": rate(row["orders_attributed"], row["unique_visitors"])}
    return row


def box_performance(period: Period, group_by: str = "box", box_id: int | None = None) -> dict:
    """Indicateurs BOX → SCANS → COMMANDES → VALEUR, par box ou par QR (box elle-même et chaque article)."""
    events = scans_in(period)
    items = live_items_in(period)
    boxes = Box.objects.order_by("code")
    if box_id:
        boxes = boxes.filter(pk=box_id)
        events = events.filter(box_id=box_id)
        items = items.filter(source_box_id=box_id)
    box_map = {box.pk: box for box in boxes}

    if group_by == "box_product":
        ev = _event_stats(events, ["box_id", "product_id"])
        # Commande venue du QR de la box : comptée sur la ligne de ce QR, pas sur l'article acheté.
        scanned = Case(
            When(source_qr__product__isnull=True, then=Value(None)),
            default=F("product_id"),
            output_field=BigIntegerField(),
        )
        od = _order_stats(items.annotate(scanned_product=scanned), ["source_box_id", "scanned_product"])
        keys = set(QRCode.objects.filter(box_id__in=box_map).values_list("box_id", "product_id").distinct())
        keys |= set(ev) | set(od)
        keys = {k for k in keys if k[0] in box_map}
        products = Product.objects.in_bulk({k[1] for k in keys if k[1] is not None})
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
