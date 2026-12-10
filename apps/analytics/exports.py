"""Exports Excel et CSV (cahier des charges §6, §7.5 et §10 : « Export Excel/CSV des données »).

Chaque export existe en deux formats, choisis par l'extension de l'URL :

- ``.xlsx`` (format par défaut de l'administration) : vrai classeur Excel, nombres et dates typés,
  montants au format « 12 000 », en-tête figé avec filtres. Le texte n'est jamais interprété comme
  une formule.
- ``.csv`` : séparateur « ; », UTF-8 avec BOM, dates au fuseau de la boutique. Toute cellule
  commençant par = + - @ est neutralisée (injection de formules dans le tableur).
"""

import csv
import io
from collections.abc import Iterable
from datetime import datetime

from django.db.models import QuerySet
from django.http import HttpResponse
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from apps.core.phone import CI_INTERNATIONAL_DIGITS, CI_PREFIX
from apps.inventory.models import StockMovement
from apps.orders.models import Order

from .selectors import Period, box_performance, top_products_sold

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


FORMATS = ("xlsx", "csv")
XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _attachment(content, content_type: str, filename: str) -> HttpResponse:
    response = HttpResponse(content, content_type=content_type)
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response["Cache-Control"] = "private, no-store"
    return response


def csv_response(filename: str, header: list[str], rows: Iterable[Iterable]) -> HttpResponse:
    buffer = io.StringIO()
    buffer.write("﻿")  # BOM : Excel reconnaît l'UTF-8 (accents)
    writer = csv.writer(buffer, delimiter=";", lineterminator="\r\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow([_cell(value) for value in row])
    return _attachment(buffer.getvalue(), "text/csv; charset=utf-8", filename)


_MONEY = '#,##0" F"'
_HEADER_FILL = PatternFill("solid", fgColor="E8F3EC")


def _xlsx_value(value):
    if value is None:
        return None
    if isinstance(value, bool):
        return "oui" if value else "non"
    if isinstance(value, datetime):  # Excel ne connaît pas les fuseaux : heure locale de la boutique
        return timezone.localtime(value).replace(tzinfo=None)
    if isinstance(value, int | float):
        return value
    return str(value)


def xlsx_response(filename: str, sheet: str, header: list[str], rows: Iterable[Iterable]) -> HttpResponse:
    """Classeur d'une feuille : en-tête en gras figé avec filtres, colonnes typées et dimensionnées."""
    workbook = Workbook()
    ws = workbook.active
    ws.title = sheet[:31]
    ws.append(header)
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.fill = _HEADER_FILL
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    money = [i for i, title in enumerate(header) if "(XOF)" in title]
    rates = [i for i, title in enumerate(header) if title.startswith("Taux")]
    widths = [min(max(len(title), 10), 40) for title in header]
    for values in rows:
        ws.append([_xlsx_value(value) for value in values])
        for i, cell in enumerate(ws[ws.max_row]):
            if cell.data_type == "f":  # texte commençant par « = » : reste du texte, jamais une formule
                cell.data_type = "s"
            if isinstance(cell.value, datetime):
                cell.number_format = "dd/mm/yyyy hh:mm"
                width = 16
            elif i in money:
                cell.number_format = _MONEY
                width = 12
            elif i in rates:
                cell.number_format = "0.0 %"
                width = 8
            else:
                width = len(str(cell.value or ""))
            widths[i] = min(max(widths[i], width + 2), 60)
    for i, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = width
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    buffer = io.BytesIO()
    workbook.save(buffer)
    return _attachment(buffer.getvalue(), XLSX_TYPE, filename)


def sheet_response(
    fmt: str, name: str, sheet: str, header: list[str], rows: Iterable[Iterable]
) -> HttpResponse:
    """Réponse au format demandé (« xlsx » ou « csv ») ; ``name`` est le nom du fichier sans extension."""
    if fmt == "csv":
        return csv_response(f"{name}.csv", header, rows)
    return xlsx_response(f"{name}.xlsx", sheet, header, rows)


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


def orders_export(queryset: QuerySet[Order], fmt: str = "xlsx") -> HttpResponse:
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

    return sheet_response(fmt, f"commandes-{_stamp()}", "Commandes", ORDER_HEADER, rows())


# --- Boxes ------------------------------------------------------------------------------------


def box_performance_export(
    period: Period, group_by: str, box_id: int | None = None, fmt: str = "xlsx"
) -> HttpResponse:
    data = box_performance(period, group_by, box_id)
    with_product = group_by == "box_product"
    header = [
        "Box",
        "Libellé",
        *(["Produit"] if with_product else []),
        "Scans",
        "dont QR de la box",
        "dont QR des articles",
        "Visiteurs uniques",
        "Commandes attribuées",
        "Unités attribuées",
        "Valeur attribuée (XOF)",
        "CA encaissé (XOF)",
        "Taux scan → commande",
    ]

    def line(label_box, label, product, row):
        return [
            label_box,
            label,
            *([product] if with_product else []),
            row["scans"],
            row["box_scans"],
            row["product_scans"],
            row["unique_visitors"],
            row["orders_attributed"],
            row["units_attributed"],
            row["order_value_attributed_xof"],
            row["paid_revenue_xof"],
            row["rates"]["scan_to_order"],
        ]

    rows = [
        line(r["box"]["code"], r["box"]["label"], (r.get("product") or {}).get("name", "QR de la box"), r)
        for r in data["results"]
    ]
    rows.append(line("TOTAL", "", "", data["totals"]))
    name = f"boxes-{period.date_from:%Y%m%d}-{period.date_to:%Y%m%d}"
    return sheet_response(fmt, name, "Performance des boxes", header, rows)


# --- Produits ---------------------------------------------------------------------------------


def products_export(period: Period, fmt: str = "xlsx") -> HttpResponse:
    """Ventes (commandes non annulées) par produit sur la période."""
    rows = [[r["name"], r["units"], r["value_xof"]] for r in top_products_sold(period, limit=None)]
    name = f"produits-{period.date_from:%Y%m%d}-{period.date_to:%Y%m%d}"
    return sheet_response(
        fmt, name, "Ventes par produit", ["Produit", "Unités vendues", "Valeur (XOF)"], rows
    )


# --- Mouvements de stock -----------------------------------------------------------------------


def stock_movements_export(queryset: QuerySet[StockMovement], fmt: str = "xlsx") -> HttpResponse:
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
    return sheet_response(fmt, f"mouvements-stock-{_stamp()}", "Mouvements de stock", header, rows())
