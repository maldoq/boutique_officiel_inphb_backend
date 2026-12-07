"""API d'administration des commandes : liste, détail, statuts, annulation, retrait au comptoir."""

from datetime import timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.accounts.capabilities import ROLE_CAPABILITIES, ROLES
from apps.audit.models import AuditLog
from apps.boxes.tests.factories import QRCodeFactory
from apps.catalog.tests.factories import ProductImageFactory, VariantFactory
from apps.inventory.choices import StockReason
from apps.inventory.models import StockMovement
from apps.orders.models import Order, OrderStatusHistory
from apps.orders.signals import order_status_changed
from apps.orders.tests.factories import make_order

pytestmark = pytest.mark.django_db

URL = "/api/v1/admin/orders/"


def detail(order):
    return f"{URL}{order.pk}/"


@pytest.fixture
def order():
    variant = VariantFactory(stock_quantity=8, size="M")
    qr = QRCodeFactory(product=variant.product, box__code="BOX-CENTRE-01")
    return make_order(
        [(variant, 2, qr)],
        customer_first_name="Awa",
        customer_last_name="Koné",
        customer_phone="+2250701020304",
        pickup_code="AB12CD",
    )


# --- Droits -----------------------------------------------------------------------------------


@pytest.mark.parametrize("role", list(ROLES))
def test_lecture_selon_le_role(admin_api_client, role, order):
    expected = 200 if "orders.view" in ROLE_CAPABILITIES[role] else 403
    client = admin_api_client(role)
    assert client.get(URL).status_code == expected
    assert client.get(detail(order)).status_code == expected
    assert client.post(f"{URL}pickup-lookup/", {"code": "AB12CD"}).status_code == expected


@pytest.mark.parametrize("role", list(ROLES))
def test_ecriture_selon_le_role(admin_api_client, role, order):
    expected = 200 if "orders.manage" in ROLE_CAPABILITIES[role] else 403
    response = admin_api_client(role).patch(f"{detail(order)}status/", {"status": "preparing"}, format="json")
    assert response.status_code == expected


def test_anonyme_401(api_client, order):
    assert api_client.get(URL).status_code == 401
    assert api_client.post(f"{detail(order)}verify-pickup/", {"pickup_code": "AB12CD"}).status_code == 401


def test_pas_de_creation_ni_suppression(admin_api_client, order):
    client = admin_api_client("ADMIN_GENERAL")
    assert client.post(URL, {}, format="json").status_code == 405
    assert client.delete(detail(order)).status_code == 405


def test_identifiant_invalide_404(admin_api_client):
    assert admin_api_client("GESTIONNAIRE_COMMANDES").get(f"{URL}pas-un-uuid/").status_code == 404


# --- Liste et détail ----------------------------------------------------------------------------


def test_liste_contenu_et_compteurs(admin_api_client, order):
    other = make_order([(VariantFactory(), 1, None)], customer_last_name="Traoré")
    Order.objects.filter(pk=other.pk).update(status="preparing")
    client = admin_api_client("GESTIONNAIRE_COMMANDES")
    COUNTS = {
        "pending": 1,
        "preparing": 1,
        "ready_for_pickup": 0,
        "collected": 0,
        "shipped": 0,
        "delivered": 0,
        "cancelled": 0,
    }

    body = client.get(URL).json()
    assert body["count"] == 2
    assert body["meta"]["status_counts"] == COUNTS
    row = next(r for r in body["results"] if r["id"] == str(order.pk))
    assert row["public_reference"] == order.public_reference
    assert row["status_label"] == "En attente de validation"
    assert row["payment_status_label"] == "Non payée"
    assert row["customer"] == {
        "first_name": "Awa",
        "last_name": "Koné",
        "phone": "+2250701020304",
        "email": "",
        "affiliation": "",
        "affiliation_label": "",
    }
    assert row["items_count"] == 2
    assert row["pickup_point"]["name"] == order.pickup_point.name

    # Le filtre de statut ne change pas les compteurs des onglets.
    filtered = client.get(URL, {"status": "preparing"}).json()
    assert filtered["count"] == 1 and filtered["meta"]["status_counts"] == COUNTS


def test_photos_des_articles_liste_et_detail(admin_api_client, order, django_assert_max_num_queries):
    """Liste et détail montrent la photo de chaque article : on situe la commande d'un coup d'œil."""
    ProductImageFactory(product=order.items.first().product, is_main=True)
    for _ in range(3):  # pas de requête par commande ni par article
        make_order([(VariantFactory(), 1, None)])
    client = admin_api_client("GESTIONNAIRE_COMMANDES")
    with django_assert_max_num_queries(14):
        body = client.get(URL).json()
    row = next(r for r in body["results"] if r["id"] == str(order.pk))
    preview = row["items_preview"][0]
    assert preview["quantity"] == 2 and preview["variant_label"] == order.items.first().variant_label
    assert preview["image_url"].startswith("http://testserver/")
    line = client.get(detail(order)).json()["items"][0]
    assert line["image_url"] == preview["image_url"]


@pytest.mark.parametrize(
    "search, found",
    [("koné", True), ("Awa Koné", True), ("0701020304", True), ("ab12cd", True), ("Diallo", False)],
)
def test_recherche(admin_api_client, order, search, found):
    body = admin_api_client("GESTIONNAIRE_COMMANDES").get(URL, {"search": search}).json()
    assert (body["count"] == 1) is found


def test_filtres_box_et_dates(admin_api_client, order):
    client = admin_api_client("GESTIONNAIRE_COMMANDES")
    box_id = order.items.get().source_box_id
    assert client.get(URL, {"box": box_id}).json()["count"] == 1
    assert client.get(URL, {"box": box_id + 999}).json()["count"] == 0
    today = timezone.localdate()
    assert client.get(URL, {"date_from": today, "date_to": today}).json()["count"] == 1
    assert client.get(URL, {"date_from": today + timedelta(days=1)}).json()["count"] == 0
    assert client.get(URL, {"date_from": "2026-12-31", "date_to": "2026-01-01"}).status_code == 400


def test_liste_nombre_de_requetes_constant(admin_api_client):
    client = admin_api_client("GESTIONNAIRE_COMMANDES")

    def count():
        with CaptureQueriesContext(connection) as context:
            assert client.get(URL).status_code == 200
        return len(context.captured_queries)

    make_order([(VariantFactory(), 1, None)])
    few = count()
    for _ in range(6):
        qr = QRCodeFactory()
        make_order([(VariantFactory(product=qr.product, size="XL"), 1, qr)])
    assert count() == few


def test_detail_lignes_attribution_et_historique(admin_api_client, order):
    OrderStatusHistory.objects.create(order=order, from_status="", to_status="pending")
    body = admin_api_client("GESTIONNAIRE_COMMANDES").get(detail(order)).json()
    assert body["pickup_code"] == "AB12CD"
    assert body["pickup_qr_payload"] == f"INPHB-PICKUP:{order.public_reference}:AB12CD"
    assert body["allowed_transitions"] == ["preparing", "ready_for_pickup", "cancelled"]
    line = body["items"][0]
    assert line["quantity"] == 2 and line["variant_label"] == "M"
    assert line["source"]["box_code"] == "BOX-CENTRE-01"
    assert body["source_box"] is None or body["source_box"]["code"]
    assert body["status_history"] == [
        {
            "from_status": None,
            "from_status_label": None,
            "to_status": "pending",
            "to_status_label": "En attente de validation",
            "changed_by": None,
            "note": "",
            "created_at": body["status_history"][0]["created_at"],
        }
    ]


# --- Statuts ------------------------------------------------------------------------------------


def test_parcours_complet_jusqu_au_retrait(admin_api_client, order, django_capture_on_commit_callbacks):
    client = admin_api_client("GESTIONNAIRE_COMMANDES", email="comptoir@inphb.ci")
    received = []
    order_status_changed.connect(lambda **kw: received.append(kw["to_status"]), weak=False, dispatch_uid="t")
    try:
        with django_capture_on_commit_callbacks(execute=True):
            body = client.patch(f"{detail(order)}status/", {"status": "preparing"}, format="json").json()
            assert body["status"] == "preparing"
            body = client.patch(
                f"{detail(order)}status/", {"status": "ready_for_pickup", "note": "Rayon B"}, format="json"
            ).json()
            assert body["status"] == "ready_for_pickup" and body["ready_at"]
            body = client.post(f"{detail(order)}verify-pickup/", {"pickup_code": " ab12cd "}).json()
    finally:
        order_status_changed.disconnect(dispatch_uid="t")

    assert body["status"] == "collected" and body["collected_at"]
    assert body["collected_by"] == "comptoir@inphb.ci"
    assert body["allowed_transitions"] == []
    assert [h["to_status"] for h in body["status_history"]] == ["preparing", "ready_for_pickup", "collected"]
    assert body["status_history"][1]["note"] == "Rayon B"
    assert received == ["preparing", "ready_for_pickup", "collected"]
    assert AuditLog.objects.filter(action="order.status_change").count() == 3


def test_transition_interdite_409(admin_api_client, order):
    client = admin_api_client("GESTIONNAIRE_COMMANDES")
    response = client.patch(
        f"{detail(order)}status/", {"status": "collected", "pickup_code": "AB12CD"}, format="json"
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "invalid_status_transition"
    order.refresh_from_db()
    assert order.status == "pending"


def test_retrait_exige_le_bon_code(admin_api_client, order):
    client = admin_api_client("GESTIONNAIRE_COMMANDES")
    # Pas encore prête : refus explicite.
    early = client.post(f"{detail(order)}verify-pickup/", {"pickup_code": "AB12CD"})
    assert early.status_code == 409
    client.patch(f"{detail(order)}status/", {"status": "ready_for_pickup"}, format="json")
    wrong = client.post(f"{detail(order)}verify-pickup/", {"pickup_code": "ZZZZZZ"})
    assert wrong.status_code == 400 and wrong.json()["error"]["code"] == "invalid_pickup_code"
    missing = client.patch(f"{detail(order)}status/", {"status": "collected"}, format="json")
    assert missing.status_code == 400 and "pickup_code" in missing.json()["error"]["details"]
    order.refresh_from_db()
    assert order.status == "ready_for_pickup"


def test_annulation_remet_le_stock_et_exige_un_motif(admin_api_client, order):
    variant = order.items.get().variant
    variant.refresh_from_db()
    before = variant.stock_quantity
    client = admin_api_client("RESPONSABLE_BOUTIQUE")

    no_reason = client.patch(f"{detail(order)}status/", {"status": "cancelled"}, format="json")
    assert no_reason.status_code == 400 and "reason" in no_reason.json()["error"]["details"]

    body = client.patch(
        f"{detail(order)}status/", {"status": "cancelled", "reason": "Client injoignable"}, format="json"
    ).json()
    assert body["status"] == "cancelled" and body["cancellation_reason"] == "Client injoignable"
    variant.refresh_from_db()
    assert variant.stock_quantity == before + 2
    movement = StockMovement.objects.get(order=order, reason=StockReason.ORDER_CANCELLED)
    assert movement.delta == 2
    # Une commande annulée est définitive.
    again = client.patch(f"{detail(order)}status/", {"status": "preparing"}, format="json")
    assert again.status_code == 409
    variant.refresh_from_db()
    assert variant.stock_quantity == before + 2


def test_statut_inconnu_400(admin_api_client, order):
    response = admin_api_client("GESTIONNAIRE_COMMANDES").patch(
        f"{detail(order)}status/", {"status": "paid"}, format="json"
    )
    assert response.status_code == 400


# --- Retrait au comptoir et note interne ------------------------------------------------------


def test_recherche_par_code_ou_qr_de_retrait(admin_api_client, order):
    client = admin_api_client("GESTIONNAIRE_COMMANDES")
    assert client.post(f"{URL}pickup-lookup/", {"code": "ab 12 cd"}).json()["id"] == str(order.pk)
    payload = f"INPHB-PICKUP:{order.public_reference}:AB12CD"
    assert client.post(f"{URL}pickup-lookup/", {"payload": payload}).json()["id"] == str(order.pk)
    # Référence et code doivent aller ensemble.
    bad = "INPHB-PICKUP:CMD-AUTRE000:AB12CD"
    assert client.post(f"{URL}pickup-lookup/", {"payload": bad}).status_code == 404
    assert client.post(f"{URL}pickup-lookup/", {"code": "INCONNU"}).status_code == 404
    assert client.post(f"{URL}pickup-lookup/", {}).status_code == 400


def test_note_interne_auditee(admin_api_client, order):
    client = admin_api_client("GESTIONNAIRE_COMMANDES")
    body = client.patch(detail(order), {"internal_note": "  Rappeler à 17 h  "}, format="json").json()
    assert body["internal_note"] == "Rappeler à 17 h"
    assert AuditLog.objects.filter(action="order.note_update").count() == 1
    # Les montants et le statut ne se modifient pas par cette route.
    client.patch(detail(order), {"internal_note": "x", "total_xof": 1, "status": "collected"}, format="json")
    order.refresh_from_db()
    assert order.status == "pending" and order.total_xof != 1
