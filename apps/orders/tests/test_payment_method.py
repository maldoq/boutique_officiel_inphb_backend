"""Moyen de paiement choisi à la commande : enregistré, exposé, jamais confondu avec un paiement réel."""

import pytest
from rest_framework.test import APIClient

from apps.catalog.tests.factories import VariantFactory
from apps.orders.models import Order, PickupPoint

pytestmark = pytest.mark.django_db


def payload(variant, **extra):
    return {
        "customer": {"first_name": "Awa", "last_name": "Koné", "phone": "0701020304"},
        "pickup_point_id": PickupPoint.objects.get(code="BOUTIQUE-CENTRE").pk,
        "items": [{"variant_id": variant.pk, "quantity": 1}],
        **extra,
    }


@pytest.mark.parametrize(
    "method, label",
    [
        ("wave", "Wave"),
        ("orange_money", "Orange Money"),
        ("mtn_momo", "MTN Mobile Money"),
        ("moov_money", "Moov Money"),
        ("tresor_money", "Trésor Money (TréMo)"),
        ("on_pickup", "Paiement au retrait"),
    ],
)
def test_moyen_choisi_enregistre_sans_paiement(method, label):
    body = (
        APIClient()
        .post("/api/v1/orders/", payload(VariantFactory(), payment_method=method), format="json")
        .json()
    )
    assert body["payment_method"] == method and body["payment_method_label"] == label
    # Choisir Wave ne rend jamais la commande « payée » (R02).
    assert body["payment_status"] == "unpaid"
    assert Order.objects.get(public_reference=body["public_reference"]).payment_method == method


def test_moyen_facultatif_et_controle():
    client = APIClient()
    body = client.post("/api/v1/orders/", payload(VariantFactory()), format="json").json()
    assert body["payment_method"] == "" and body["payment_method_label"] == ""
    bad = client.post("/api/v1/orders/", payload(VariantFactory(), payment_method="paypal"), format="json")
    assert bad.status_code == 400 and "payment_method" in bad.json()["error"]["details"]


def test_moyens_annonces_dans_la_configuration():
    methods = APIClient().get("/api/v1/app/config/").json()["payment"]["methods"]
    assert [m["id"] for m in methods] == [
        "wave",
        "orange_money",
        "mtn_momo",
        "moov_money",
        "tresor_money",
        "on_pickup",
    ]
    assert all(m["online"] is False for m in methods)
    assert {m["kind"] for m in methods} == {"mobile_money", "on_pickup"}


def test_admin_voit_et_filtre_le_moyen(admin_api_client):
    APIClient().post("/api/v1/orders/", payload(VariantFactory(), payment_method="wave"), format="json")
    APIClient().post("/api/v1/orders/", payload(VariantFactory(), payment_method="on_pickup"), format="json")
    staff = admin_api_client("GESTIONNAIRE_COMMANDES")
    rows = staff.get("/api/v1/admin/orders/", {"payment_method": "wave"}).json()["results"]
    assert len(rows) == 1 and rows[0]["payment_method_label"] == "Wave"
