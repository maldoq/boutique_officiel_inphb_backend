"""Tableau de bord, performance des boxes et exports Excel / CSV."""

import csv
import io
import uuid
from datetime import timedelta

import pytest
from django.utils import timezone
from freezegun import freeze_time
from openpyxl import load_workbook

from apps.accounts.capabilities import ROLE_CAPABILITIES, ROLES
from apps.accounts.tests.factories import UserFactory
from apps.audit.models import AuditLog
from apps.boxes.tests.factories import QRCodeFactory
from apps.catalog.tests.factories import VariantFactory
from apps.customers.models import CustomerProfile
from apps.inventory.choices import StockReason
from apps.inventory.services import adjust_stock
from apps.orders.models import Order
from apps.orders.tests.factories import make_order
from apps.tracking.models import TrackingEvent

pytestmark = pytest.mark.django_db

SUMMARY = "/api/v1/admin/dashboard/summary/"
BOXES = "/api/v1/admin/analytics/box-performance/"
EXPORTS = "/api/v1/admin/exports/"


def event(event_type, visitor, qr=None, **fields):
    if qr is not None:
        fields.setdefault("box", qr.box)
        fields.setdefault("product", qr.product)
        fields["qr"] = qr
    return TrackingEvent.objects.create(event_type=event_type, visitor_id=visitor, **fields)


def read_csv(response) -> list[list[str]]:
    text = response.content.decode("utf-8")
    assert text.startswith("﻿")
    return list(csv.reader(io.StringIO(text[1:]), delimiter=";"))


def read_xlsx(response):
    assert response["Content-Type"] == XLSX
    sheet = load_workbook(io.BytesIO(response.content)).active
    return sheet, [[cell.value for cell in row] for row in sheet.iter_rows()]


XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@pytest.fixture
def scenario():
    """Deux boxes exposant le même produit ; 3 visiteurs ; 2 commandes attribuées, 1 annulée, 1 sans QR."""
    variant = VariantFactory(stock_quantity=50, product__price_xof=12000)
    centre = QRCodeFactory(product=variant.product, box__code="BOX-CENTRE-01", box__label="Hall Centre")
    esa = QRCodeFactory(product=variant.product, box__code="BOX-ESA-01", box__label="Hall ESA")
    v1, v2, v3 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    for visitor in (v1, v2):
        event("qr_scan", visitor, centre)
    event("qr_scan", v1, centre)  # second scan du même visiteur
    event("qr_scan", v3, esa)
    event("product_view", v3, esa)  # ancien suivi de navigation : ignoré partout
    paid = make_order([(variant, 2, centre)], visitor_id=v1)
    Order.objects.filter(pk=paid.pk).update(payment_status="paid")
    make_order([(variant, 1, esa)], visitor_id=v3)
    cancelled = make_order([(variant, 5, centre)])
    Order.objects.filter(pk=cancelled.pk).update(
        status="cancelled", cancelled_at=timezone.now(), cancellation_reason="Test"
    )
    make_order([(variant, 1, None)])
    return {"variant": variant, "centre": centre, "esa": esa}


# --- Droits -----------------------------------------------------------------------------------


@pytest.mark.parametrize("role", list(ROLES))
def test_droits_statistiques(admin_api_client, role):
    expected = 200 if "analytics.view" in ROLE_CAPABILITIES[role] else 403
    client = admin_api_client(role)
    assert client.get(SUMMARY).status_code == expected
    assert client.get(BOXES).status_code == expected


@pytest.mark.parametrize("role", list(ROLES))
def test_droits_exports(admin_api_client, role):
    caps = ROLE_CAPABILITIES[role]
    client = admin_api_client(role)
    export = "analytics.export" in caps
    assert client.get(f"{EXPORTS}box-performance.csv").status_code == (200 if export else 403)
    assert client.get(f"{EXPORTS}products.csv").status_code == (200 if export else 403)
    orders_ok = export and "orders.view" in caps
    assert client.get(f"{EXPORTS}orders.csv").status_code == (200 if orders_ok else 403)
    assert client.get(f"{EXPORTS}orders.xlsx").status_code == (200 if orders_ok else 403)
    stock_ok = export and "stock.view" in caps
    assert client.get(f"{EXPORTS}stock-movements.csv").status_code == (200 if stock_ok else 403)


def test_anonyme_401(api_client):
    for url in (SUMMARY, BOXES, f"{EXPORTS}orders.csv"):
        assert api_client.get(url).status_code == 401


# --- Synthèse ---------------------------------------------------------------------------------


def test_synthese(admin_api_client, scenario):
    body = admin_api_client("ADMIN_GENERAL").get(SUMMARY).json()
    today = timezone.localdate()
    assert body["period"] == {
        "date_from": (today - timedelta(days=29)).isoformat(),
        "date_to": today.isoformat(),
    }
    # 3 commandes non annulées : 24 000 + 12 000 + 12 000.
    assert body["orders_count"] == 3
    assert body["order_value_xof"] == 48000
    assert body["paid_revenue_xof"] == 24000
    assert body["average_order_value_xof"] == 16000
    by_status = {row["status"]: row["count"] for row in body["orders_by_status"]}
    assert by_status == {**dict.fromkeys(by_status, 0), "pending": 3, "cancelled": 1}
    assert {"shipped", "delivered"} <= set(by_status)  # statuts de livraison présents à 0
    assert body["orders_to_prepare"] == 3
    assert body["qr"] == {
        "scans": 4,
        "box_scans": 0,
        "product_scans": 4,
        "unique_visitors": 3,
        "orders_attributed": 2,
    }
    assert len(body["daily"]) == 30  # un point par jour, jours vides compris
    assert sum(day["orders"] for day in body["daily"]) == 3
    assert sum(day["value_xof"] for day in body["daily"]) == 48000
    assert body["top_products_sold"][0]["units"] == 4  # l'annulée (5 unités) est exclue
    assert body["sales_by_category"][0]["value_xof"] == 48000
    assert (
        sum(row["orders"] for row in body["sales_by_pickup_point"]) == 3
    )  # un point par commande (fabrique)
    assert "order_value_xof" in body["definitions"]


def test_synthese_vide_sans_division_par_zero(admin_api_client):
    body = admin_api_client("ADMIN_GENERAL").get(SUMMARY).json()
    assert body["orders_count"] == 0
    assert body["average_order_value_xof"] is None
    assert body["customers"]["total"] == 0 and body["qr"]["scans"] == 0


def test_metriques_clients_par_profil(admin_api_client):
    def customer(email, affiliation, *, is_active=True):
        user = UserFactory(email=email, is_staff=False, is_active=is_active)
        return CustomerProfile.objects.create(user=user, affiliation=affiliation)

    with freeze_time(timezone.now() - timedelta(days=90)):
        customer("ancien@exemple.ci", "student")
    customer("a@exemple.ci", "student")
    customer("b@exemple.ci", "staff")
    customer("c@exemple.ci", "external")
    customer("ferme@exemple.ci", "external", is_active=False)
    make_order([(VariantFactory(product__price_xof=1000), 2, None)], customer_affiliation="student")
    make_order([(VariantFactory(), 1, None)])  # profil non déclaré

    data = admin_api_client("ADMIN_GENERAL").get(SUMMARY).json()["customers"]
    assert (data["total"], data["new"], data["internal"], data["external"]) == (4, 3, 3, 1)
    rows = {row["affiliation"]: row for row in data["by_affiliation"]}
    assert (rows["student"]["total"], rows["student"]["new"], rows["student"]["orders"]) == (2, 1, 1)
    assert rows["student"]["value_xof"] == 2000 and rows["student"]["internal"] is True
    assert rows["external"]["internal"] is False and rows["external"]["total"] == 1
    assert data["orders_without_affiliation"] == 1


def test_scans_et_commandes_du_qr_de_box(admin_api_client):
    variant = VariantFactory(stock_quantity=5, product__price_xof=5000)
    own = QRCodeFactory(product=None, box__code="BOX-CENTRE-01")
    article = QRCodeFactory(product=variant.product, box=own.box)
    visitor = uuid.uuid4()
    event("qr_scan", visitor, own)
    event("qr_scan", visitor, article)
    order = make_order([(variant, 1, article)], visitor_id=visitor)
    order.items.update(source_qr=own)  # commande passée après le scan du QR de la box
    client = admin_api_client("ADMIN_GENERAL")
    (row,) = client.get(BOXES).json()["results"]
    assert (row["scans"], row["box_scans"], row["product_scans"], row["unique_visitors"]) == (2, 1, 1, 1)
    by_qr = {
        (r["product"] or {}).get("id"): r
        for r in client.get(BOXES, {"group_by": "box_product"}).json()["results"]
    }
    assert by_qr[None]["scans"] == 1 and by_qr[None]["orders_attributed"] == 1
    assert by_qr[variant.product_id]["scans"] == 1 and by_qr[variant.product_id]["orders_attributed"] == 0


def test_periode(admin_api_client, scenario):
    client = admin_api_client("ADMIN_GENERAL")
    tomorrow = timezone.localdate() + timedelta(days=1)
    assert client.get(SUMMARY, {"date_from": tomorrow, "date_to": tomorrow}).json()["orders_count"] == 0
    assert client.get(SUMMARY, {"date_from": "2026-12-31", "date_to": "2026-01-01"}).status_code == 400
    assert client.get(SUMMARY, {"date_from": "2024-01-01", "date_to": "2026-01-01"}).status_code == 400
    assert client.get(SUMMARY, {"date_from": "pas-une-date"}).status_code == 400


def test_commande_hors_periode_exclue(admin_api_client):
    with freeze_time(timezone.now() - timedelta(days=60)):
        make_order([(VariantFactory(), 1, None)])
    assert admin_api_client("ADMIN_GENERAL").get(SUMMARY).json()["orders_count"] == 0


# --- Performance des boxes --------------------------------------------------------------------


def test_performance_par_box(admin_api_client, scenario):
    body = admin_api_client("ADMIN_GENERAL").get(BOXES).json()
    assert body["group_by"] == "box"
    rows = {row["box"]["code"]: row for row in body["results"]}
    centre, esa = rows["BOX-CENTRE-01"], rows["BOX-ESA-01"]
    assert centre["scans"] == 3 and centre["unique_visitors"] == 2
    assert centre["product_scans"] == 3 and centre["box_scans"] == 0
    assert centre["orders_attributed"] == 1 and centre["units_attributed"] == 2
    assert centre["order_value_attributed_xof"] == 24000 and centre["paid_revenue_xof"] == 24000
    assert centre["rates"] == {"scan_to_order": 0.5}
    assert esa["scans"] == 1 and esa["orders_attributed"] == 1 and esa["paid_revenue_xof"] == 0
    totals = body["totals"]
    assert totals["scans"] == 4 and totals["unique_visitors"] == 3
    assert totals["orders_attributed"] == 2 and totals["order_value_attributed_xof"] == 36000
    assert totals["rates"]["scan_to_order"] == round(2 / 3, 4)


def test_performance_par_box_et_produit_et_filtre_box(admin_api_client, scenario):
    client = admin_api_client("ADMIN_GENERAL")
    body = client.get(BOXES, {"group_by": "box_product"}).json()
    assert {(r["box"]["code"], r["product"]["id"]) for r in body["results"]} == {
        ("BOX-CENTRE-01", scenario["variant"].product_id),
        ("BOX-ESA-01", scenario["variant"].product_id),
    }
    only = client.get(BOXES, {"box": scenario["esa"].box_id}).json()
    assert [r["box"]["code"] for r in only["results"]] == ["BOX-ESA-01"]
    assert only["totals"]["scans"] == 1
    assert client.get(BOXES, {"group_by": "produit"}).status_code == 400


def test_box_sans_activite_presente_a_zero(admin_api_client):
    QRCodeFactory(box__code="BOX-ESTP-01")
    row = admin_api_client("ADMIN_GENERAL").get(BOXES).json()["results"][0]
    assert row["scans"] == 0 and row["rates"]["scan_to_order"] is None


# --- Exports Excel / CSV ------------------------------------------------------------------------------


def test_export_commandes_filtre_et_audite(admin_api_client, scenario):
    client = admin_api_client("ADMIN_GENERAL")
    response = client.get(f"{EXPORTS}orders.csv", {"status": "cancelled"})
    assert response.status_code == 200
    assert response["Content-Type"] == "text/csv; charset=utf-8"
    assert response["Content-Disposition"].startswith('attachment; filename="commandes-')
    rows = read_csv(response)
    assert rows[0][0] == "Référence" and len(rows) == 2
    assert rows[1][2] == "Annulée" and rows[1][-1] == "Test"
    assert len(read_csv(client.get(f"{EXPORTS}orders.csv"))) == 5
    log = AuditLog.objects.filter(action="export.orders", actor=client.user).earliest("created_at")
    assert log.changes["filters"][1] == {"status": "cancelled"}
    assert client.get(f"{EXPORTS}orders.csv", {"date_from": "x"}).status_code == 400


def test_export_neutralise_les_formules(admin_api_client):
    make_order([(VariantFactory(), 1, None)], customer_last_name='=HYPERLINK("http://x")')
    rows = read_csv(admin_api_client("ADMIN_GENERAL").get(f"{EXPORTS}orders.csv"))
    assert rows[1][6].startswith("'=")  # colonne Nom


def test_export_boxes_et_produits(admin_api_client, scenario):
    client = admin_api_client("ADMIN_GENERAL")
    rows = read_csv(client.get(f"{EXPORTS}box-performance.csv"))
    assert rows[0][:3] == ["Box", "Libellé", "Scans"]
    assert rows[1][0] == "BOX-CENTRE-01" and rows[1][2] == "3"
    assert rows[1][-1] == "0,5"  # décimales à la française
    assert rows[-1][0] == "TOTAL"
    with_product = read_csv(client.get(f"{EXPORTS}box-performance.csv", {"group_by": "box_product"}))
    assert with_product[0][2] == "Produit"
    products = read_csv(client.get(f"{EXPORTS}products.csv"))
    assert products[0] == ["Produit", "Unités vendues", "Valeur (XOF)"]
    assert products[1][1:] == ["4", "48000"]


def test_export_mouvements_de_stock(admin_api_client, make_staff):
    variant = VariantFactory(stock_quantity=0)
    user = make_staff("ADMIN_GENERAL", email="stock@inphb.ci")
    adjust_stock(variant_id=variant.pk, user=user, reason=StockReason.RESTOCK, delta=12)
    rows = read_csv(admin_api_client("ADMIN_GENERAL").get(f"{EXPORTS}stock-movements.csv"))
    assert rows[0][0] == "Date" and len(rows) == 2
    assert rows[1][4] == "Réassort" and rows[1][5] == "12" and rows[1][8] == "stock@inphb.ci"


@pytest.mark.parametrize(
    "phone, expected",
    [("+2250701020304", "07 01 02 03 04"), ("+33612345678", "00 33 612345678"), ("", "")],
)
def test_telephone_lisible_dans_excel(phone, expected):
    from apps.analytics.exports import phone_for_sheet

    assert phone_for_sheet(phone) == expected


def test_export_commandes_telephone_sans_apostrophe(admin_api_client):
    make_order([(VariantFactory(), 1, None)], customer_phone="+2250701020304")
    rows = read_csv(admin_api_client("ADMIN_GENERAL").get(f"{EXPORTS}orders.csv"))
    assert rows[1][7] == "07 01 02 03 04"  # colonne Téléphone


# --- Exports Excel -----------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["orders", "box-performance", "products", "stock-movements"])
def test_chaque_export_existe_en_excel(admin_api_client, name):
    response = admin_api_client("ADMIN_GENERAL").get(f"{EXPORTS}{name}.xlsx")
    assert response.status_code == 200
    assert response["Content-Disposition"].endswith('.xlsx"')
    sheet, rows = read_xlsx(response)
    assert rows[0][0] and sheet.freeze_panes == "A2" and sheet.auto_filter.ref


def test_format_inconnu_refuse(admin_api_client):
    assert admin_api_client("ADMIN_GENERAL").get(f"{EXPORTS}orders.pdf").status_code == 404


def test_export_excel_commandes_types_et_audit(admin_api_client, scenario):
    client = admin_api_client("ADMIN_GENERAL")
    sheet, rows = read_xlsx(client.get(f"{EXPORTS}orders.xlsx", {"status": "cancelled"}))
    assert rows[0][0] == "Référence" and len(rows) == 2
    assert rows[1][2] == "Annulée" and rows[1][-1] == "Test"
    total = rows[0].index("Total (XOF)")
    assert rows[1][total] == 60000 and sheet.cell(2, total + 1).number_format == '#,##0" F"'
    created = sheet.cell(2, 2)
    assert created.is_date and created.value.tzinfo is None
    assert AuditLog.objects.filter(action="export.orders", actor=client.user).exists()


def test_export_excel_sans_formule(admin_api_client):
    make_order(
        [(VariantFactory(), 1, None)],
        customer_last_name='=HYPERLINK("http://x")',
        customer_phone="+2250701020304",
    )
    sheet, rows = read_xlsx(admin_api_client("ADMIN_GENERAL").get(f"{EXPORTS}orders.xlsx"))
    name = sheet.cell(2, 7)
    assert name.value == '=HYPERLINK("http://x")' and name.data_type == "s"
    assert rows[1][7] == "07 01 02 03 04"


def test_export_excel_boxes_taux_et_total(admin_api_client, scenario):
    sheet, rows = read_xlsx(admin_api_client("ADMIN_GENERAL").get(f"{EXPORTS}box-performance.xlsx"))
    assert rows[1][0] == "BOX-CENTRE-01" and rows[1][2] == 3
    assert rows[1][-1] == 0.5 and sheet.cell(2, len(rows[0])).number_format == "0.0 %"
    assert rows[-1][0] == "TOTAL"
