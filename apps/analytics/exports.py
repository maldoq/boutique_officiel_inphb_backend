"""Exports CSV (cahier des charges §6, §7.5 et §10 : « Export Excel/CSV des données »).

Format pensé pour Excel en français : séparateur « ; », UTF-8 avec BOM, montants en entiers XOF,
dates au fuseau de la boutique. Toute cellule commençant par = + - @ est neutralisée (injection de
formules dans le tableur).
"""

import csv
import io
from collections.abc import Iterable

from django.db.models import QuerySet
from django.http import HttpResponse
from django.utils import timezone

from apps.core.phone import CI_INTERNATIONAL_DIGITS, CI_PREFIX
from apps.inventory.models import StockMovement
from apps.orders.models import Order

from .selectors import Period, box_performance, top_products_sold, top_products_viewed

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "oui" if value else "non"
    if hasattr(value, "astimezone"):  # datetime : heure locale lisible
        return timezone.localtime(value).strftime("%Y-%m-%d %H:%M")
    if isinstance(value, int | float):
        return str(value).replace(".", ",")  # décimales à la française
    text = str(value)
    return f"'{text}" if text.startswith(_FORMULA_PREFIXES) else text


def phone_for_sheet(phone: str) -> str:
    """Numéro lisible et conservé tel quel par Excel (espaces : texte, zéro initial gardé, aucun « + »).

    « +2250700000000 » → « 07 00 00 00 00 » ; un numéro étranger → « 00 33 612345678 ».
    """
    digits = "".join(ch for ch in str(phone or "") if ch.isdigit())
    if not digits:
        return ""
    if str(phone).startswith(CI_PREFIX) and len(digits) == CI_INTERNATIONAL_DIGITS:
        national = digits[len(CI_PREFIX) - 1 :]
        return " ".join(national[i : i + 2] for i in range(0, len(national), 2))
    return f"00 {digits[:2]} {digits[2:]}".strip()


def csv_response(filename: str, header: list[str], rows: Iterable[Iterable]) -> HttpResponse:
    buffer = io.StringIO()
    buffer.write("﻿")  # BOM : Excel reconnaît l'UTF-8 (accents)
    writer = csv.writer(buffer, delimiter=";", lineterminator="\r\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow([_cell(value) for value in row])
    response = HttpResponse(buffer.getvalue(), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response["Cache-Control"] = "private, no-store"
    return response


def _stamp() -> str:
    return timezone.localtime().strftime("%Y%m%d-%H%M")


# --- Commandes --------------------------------------------------------------------------------

ORDER_HEADER = [
    "Référence",
    "Créée le",
    "Statut",
    "Paiement",
    "Moyen choisi",
    "Prénom",
    "Nom",
    "Téléphone",
    "E-mail",
    "Point de retrait",
    "Canal",
    "Unités",
    "Sous-total (XOF)",
    "Remise (XOF)",
    "Frais (XOF)",
    "Total (XOF)",
    "Boxes sources",
    "Prête le",
    "Retirée le",
    "Annulée le",
    "Motif d'annulation",
]


def orders_csv(queryset: QuerySet[Order]) -> HttpResponse:
    queryset = queryset.prefetch_related("items__source_box")

    def rows():
        for order in queryset.iterator(chunk_size=500):
            items = list(order.items.all())
            boxes = sorted({item.source_box.code for item in items if item.source_box_id})
            yield [
                order.public_reference,
                order.created_at,
                order.get_status_display(),
                order.get_payment_status_display(),
                order.get_payment_method_display(),
                order.customer_first_name,
                order.customer_last_name,
                phone_for_sheet(order.customer_phone),
                order.customer_email,
                order.pickup_point.name if order.pickup_point_id else "",
                order.channel,
                sum(item.quantity for item in items),
                order.subtotal_xof,
                order.discount_xof,
                order.shipping_fee_xof,
                order.total_xof,
                ", ".join(boxes),
                order.ready_at,
                order.collected_at,
                order.cancelled_at,
                order.cancellation_reason,
            ]

    return csv_response(f"commandes-{_stamp()}.csv", ORDER_HEADER, rows())


# --- Boxes ------------------------------------------------------------------------------------


def box_performance_csv(period: Period, group_by: str, box_id: int | None = None) -> HttpResponse:
    data = box_performance(period, group_by, box_id)
    with_product = group_by == "box_product"
    header = [
        "Box",
        "Libellé",
        *(["Produit"] if with_product else []),
        "Scans",
        "Visiteurs uniques",
        "Vues produit",
        "Ajouts panier",
        "Commandes attribuées",
        "Unités attribuées",
        "Valeur attribuée (XOF)",
        "CA encaissé (XOF)",
        "Taux scan → vue",
        "Taux vue → panier",
        "Taux scan → commande",
    ]

    def line(label_box, label, product, row):
        rates = row["rates"]
        return [
            label_box,
            label,
            *([product] if with_product else []),
            row["scans"],
            row["unique_visitors"],
            row["product_views"],
            row["add_to_cart"],
            row["orders_attributed"],
            row["units_attributed"],
            row["order_value_attributed_xof"],
            row["paid_revenue_xof"],
            rates["scan_to_view"],
            rates["view_to_cart"],
            rates["scan_to_order"],
        ]

    rows = [
        line(r["box"]["code"], r["box"]["label"], (r.get("product") or {}).get("name", ""), r)
        for r in data["results"]
    ]
    rows.append(line("TOTAL", "", "", data["totals"]))
    name = f"boxes-{period.date_from:%Y%m%d}-{period.date_to:%Y%m%d}.csv"
    return csv_response(name, header, rows)


# --- Produits ---------------------------------------------------------------------------------


def products_csv(period: Period) -> HttpResponse:
    """Ventes (commandes non annulées) et consultations par produit sur la période."""
    sold = {row["product_id"]: row for row in top_products_sold(period, limit=None)}
    viewed = {row["product_id"]: row for row in top_products_viewed(period, limit=None)}
    names = {pk: row["name"] for pk, row in {**viewed, **sold}.items()}
    ordered = sorted(names, key=lambda pk: (-(sold.get(pk, {}).get("units") or 0), names[pk] or ""))
    rows = [
        [
            names[pk],
            sold.get(pk, {}).get("units", 0),
            sold.get(pk, {}).get("value_xof", 0),
            viewed.get(pk, {}).get("views", 0),
        ]
        for pk in ordered
    ]
    name = f"produits-{period.date_from:%Y%m%d}-{period.date_to:%Y%m%d}.csv"
    return csv_response(name, ["Produit", "Unités vendues", "Valeur (XOF)", "Consultations"], rows)


# --- Mouvements de stock -----------------------------------------------------------------------


def stock_movements_csv(queryset: QuerySet[StockMovement]) -> HttpResponse:
    queryset = queryset.select_related("variant__product", "order", "created_by").order_by("created_at", "id")

    def rows():
        for movement in queryset.iterator(chunk_size=500):
            yield [
                movement.created_at,
                movement.variant.product.name,
                movement.variant.label,
                movement.variant.sku,
                movement.get_reason_display(),
                movement.delta,
                movement.balance_after,
                movement.order.public_reference if movement.order_id else "",
                movement.created_by.email if movement.created_by_id else "",
                movement.note,
            ]

    header = [
        "Date",
        "Produit",
        "Variante",
        "SKU",
        "Motif",
        "Variation",
        "Stock après",
        "Commande",
        "Par",
        "Note",
    ]
    return csv_response(f"mouvements-stock-{_stamp()}.csv", header, rows())
