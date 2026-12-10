"""Livraison (Phase 2) : fermée par défaut, commande livrée, suivi par étapes, statuts synchronisés."""

import pytest
from rest_framework.test import APIClient

from apps.audit.models import AuditLog
from apps.catalog.tests.factories import VariantFactory
from apps.orders.models import DeliveryZone, Order, PickupPoint, Shipment, ShipmentEvent

pytestmark = pytest.mark.django_db

ADDRESS = {
    "city": "Yamoussoukro",
    "district": "Habitat",
    "landmark": "Derrière la pharmacie du Lac",
    "instructions": "Appeler avant d'arriver",
}


@pytest.fixture
def zone(settings):
    settings.DELIVERY_ENABLED = True
    return DeliveryZone.objects.create(
        code="yamoussoukro", name="Yamoussoukro", fee_xof=1500, min_days=1, max_days=2
    )


def payload(variant, **extra):
    return {
        "customer": {"first_name": "Awa", "last_name": "Koné", "phone": "0701020304"},
        "items": [{"variant_id": variant.pk, "quantity": 2}],
        **extra,
    }


def create(variant, zone, **address):
    body = {"fulfillment_method": "delivery", "delivery": {"zone_id": zone.pk, **ADDRESS, **address}}
    response = APIClient().post("/api/v1/orders/", payload(variant, **body), format="json")
    assert response.status_code == 201, response.json()
    return Order.objects.get(public_reference=response.json()["public_reference"]), response.json()


# --- Ouverture de la livraison ------------------------------------------------------------------


def test_livraison_fermee_par_defaut(api_client):
    variant = VariantFactory()
    response = api_client.post(
        "/api/v1/orders/",
        payload(variant, fulfillment_method="delivery", delivery={"zone_id": 1, **ADDRESS}),
        format="json",
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "delivery_unavailable"
    config = api_client.get("/api/v1/app/config/").json()
    assert config["features"]["delivery"] is False and config["delivery_zones"] == []
    assert api_client.get("/api/v1/delivery/zones/").json() == []


def test_zones_annoncees_quand_ouverte(api_client, zone):
    DeliveryZone.objects.create(code="ABIDJAN", name="Abidjan", fee_xof=3000, is_active=False)
    zones = api_client.get("/api/v1/delivery/zones/").json()
    assert zones == [
        {
            "id": zone.pk,
            "code": "YAMOUSSOUKRO",
            "name": "Yamoussoukro",
            "kind": "national",
            "description": "",
            "fee_xof": 1500,
            "min_days": 1,
            "max_days": 2,
            "restricted_to": [],
            "places": [],
        }
    ]
    assert api_client.get("/api/v1/app/config/").json()["features"]["delivery"] is True


# --- Création d'une commande livrée --------------------------------------------------------------


def test_commande_livree_frais_serveur_et_suivi_initial(zone):
    variant = VariantFactory(product__price_xof=5000)
    order, body = create(variant, zone)
    assert order.fulfillment_method == "delivery" and order.pickup_point is None
    assert (order.subtotal_xof, order.shipping_fee_xof, order.total_xof) == (10000, 1500, 11500)
    shipment = order.shipment
    assert shipment.recipient_name == "Awa Koné" and shipment.recipient_phone == "+2250701020304"
    assert shipment.estimated_delivery_date is not None and shipment.fee_xof == 1500
    assert list(shipment.events.values_list("status", flat=True)) == ["pending"]
    # Réponse : bloc livraison complet (le client vient de commander).
    assert body["fulfillment_method_label"] == "Livraison" and body["pickup_point"] is None
    assert body["delivery"]["landmark"] == "Derrière la pharmacie du Lac"
    assert body["delivery"]["events"][0]["status_label"] == "En attente d'expédition"


@pytest.mark.parametrize(
    "delivery, code",
    [
        ({"zone_id": 999, **ADDRESS}, "delivery_zone_unavailable"),
        ({"zone_id": None, "city": "Yamoussoukro"}, "validation_error"),
    ],
)
def test_adresse_ou_zone_invalide(zone, delivery, code):
    if delivery.get("zone_id") is None:
        delivery = {"zone_id": zone.pk, "city": "Yamoussoukro"}  # ni adresse ni repère
    response = APIClient().post(
        "/api/v1/orders/",
        payload(VariantFactory(), fulfillment_method="delivery", delivery=delivery),
        format="json",
    )
    assert response.status_code == 400 and response.json()["error"]["code"] == code
    assert not Order.objects.exists()


def test_retrait_exige_toujours_un_point():
    response = APIClient().post("/api/v1/orders/", payload(VariantFactory()), format="json")
    assert response.status_code == 400 and "pickup_point_id" in response.json()["error"]["details"]


# --- Suivi public -----------------------------------------------------------------------------------


def test_suivi_public_sans_adresse_et_detail_avec(zone):
    order, _ = create(VariantFactory(), zone)
    client = APIClient()
    public = client.get(f"/api/v1/orders/{order.public_reference}/").json()["delivery"]
    assert public["city"] == "Yamoussoukro" and public["zone"] == "Yamoussoukro"
    assert "landmark" not in public and "recipient_phone" not in public
    detail = client.post(
        "/api/v1/orders/lookup/", {"public_reference": order.public_reference, "phone": "0701020304"}
    ).json()["delivery"]
    assert detail["landmark"] == "Derrière la pharmacie du Lac"


def test_retrait_en_boutique_sans_bloc_livraison():
    point = PickupPoint.objects.get(code="BOUTIQUE-CENTRE")
    body = (
        APIClient()
        .post("/api/v1/orders/", payload(VariantFactory(), pickup_point_id=point.pk), format="json")
        .json()
    )
    assert body["delivery"] is None and body["fulfillment_method_label"] == "Retrait en boutique"


# --- Suivi par le personnel -----------------------------------------------------------------------


def events_url(order):
    return f"/api/v1/admin/orders/{order.pk}/shipment/events/"


def test_parcours_complet_de_livraison(zone, admin_api_client):
    variant = VariantFactory(stock_quantity=10)
    order, _ = create(variant, zone)
    staff = admin_api_client("GESTIONNAIRE_COMMANDES", email="livraison@inphb.ci")

    updated = staff.patch(
        f"/api/v1/admin/orders/{order.pk}/shipment/",
        {"carrier": "Livreur Boutique", "tracking_number": "YAK-0001", "courier_phone": "05 06 07 08 09"},
        format="json",
    ).json()
    assert updated["shipment"]["carrier"] == "Livreur Boutique"
    assert updated["shipment"]["courier_phone"] == "+2250506070809"

    assert staff.post(events_url(order), {"status": "preparing"}).json()["status"] == "preparing"
    body = staff.post(
        events_url(order), {"status": "handed_to_carrier", "location": "Boutique Centre"}
    ).json()
    assert body["status"] == "shipped" and body["shipped_at"]
    body = staff.post(events_url(order), {"status": "failed_attempt", "note": "Client absent"}).json()
    assert body["status"] == "shipped" and body["shipment"]["delivery_attempts"] == 1
    staff.post(events_url(order), {"status": "out_for_delivery"})
    body = staff.post(events_url(order), {"status": "delivered", "received_by": "Awa Koné"}).json()
    assert body["status"] == "delivered" and body["delivered_at"]
    assert body["shipment"]["received_by"] == "Awa Koné"
    assert [e["status"] for e in body["shipment"]["events"]] == [
        "pending",
        "preparing",
        "handed_to_carrier",
        "failed_attempt",
        "out_for_delivery",
        "delivered",
    ]
    assert [h["to_status"] for h in body["status_history"]] == [
        "pending",
        "preparing",
        "shipped",
        "delivered",
    ]
    assert AuditLog.objects.filter(action="shipment.event").count() == 5

    # Livraison terminée : plus rien ne bouge.
    closed = staff.post(events_url(order), {"status": "in_transit"})
    assert closed.status_code == 409 and closed.json()["error"]["code"] == "shipment_closed"
    # Le client suit tout cela publiquement.
    public = APIClient().get(f"/api/v1/orders/{order.public_reference}/").json()
    assert public["status_label"] == "Livrée" and len(public["delivery"]["events"]) == 6


def test_livraison_directe_depuis_la_preparation(zone, admin_api_client):
    order, _ = create(VariantFactory(), zone)
    staff = admin_api_client("GESTIONNAIRE_COMMANDES")
    staff.post(events_url(order), {"status": "preparing"})
    body = staff.post(events_url(order), {"status": "delivered"}).json()
    assert body["status"] == "delivered"
    assert [h["to_status"] for h in body["status_history"]] == [
        "pending",
        "preparing",
        "shipped",
        "delivered",
    ]


def test_etape_anterieure_ne_fait_pas_reculer_la_commande(zone, admin_api_client):
    order, _ = create(VariantFactory(), zone)
    staff = admin_api_client("GESTIONNAIRE_COMMANDES")
    staff.post(events_url(order), {"status": "in_transit"})
    body = staff.post(events_url(order), {"status": "preparing", "note": "Colis reconditionné"}).json()
    assert body["status"] == "shipped" and body["shipment"]["status"] == "preparing"


def test_retour_annule_et_remet_en_stock(zone, admin_api_client):
    variant = VariantFactory(stock_quantity=10)
    order, _ = create(variant, zone)
    variant.refresh_from_db()
    assert variant.stock_quantity == 8
    staff = admin_api_client("GESTIONNAIRE_COMMANDES")
    staff.post(events_url(order), {"status": "in_transit"})
    missing = staff.post(events_url(order), {"status": "returned"})
    assert missing.status_code == 400 and "reason" in missing.json()["error"]["details"]
    body = staff.post(events_url(order), {"status": "returned", "reason": "Adresse introuvable"}).json()
    assert body["status"] == "cancelled" and body["cancellation_reason"] == "Adresse introuvable"
    variant.refresh_from_db()
    assert variant.stock_quantity == 10


def test_statuts_de_livraison_reserves_au_suivi(zone, admin_api_client):
    order, _ = create(VariantFactory(), zone)
    staff = admin_api_client("GESTIONNAIRE_COMMANDES")
    detail = staff.get(f"/api/v1/admin/orders/{order.pk}/").json()
    assert detail["allowed_transitions"] == ["preparing", "ready_for_pickup", "cancelled"]
    staff.patch(f"/api/v1/admin/orders/{order.pk}/status/", {"status": "preparing"}, format="json")
    refused = staff.patch(f"/api/v1/admin/orders/{order.pk}/status/", {"status": "shipped"}, format="json")
    assert refused.status_code == 409 and "suivi de livraison" in refused.json()["error"]["message"]
    # « Prête » : la livraison entre dans la file d'attente des livreurs.
    ready = staff.patch(
        f"/api/v1/admin/orders/{order.pk}/status/", {"status": "ready_for_pickup"}, format="json"
    )
    assert ready.status_code == 200
    order.shipment.refresh_from_db()
    assert order.shipment.status == "ready"
    collected = staff.patch(
        f"/api/v1/admin/orders/{order.pk}/status/",
        {"status": "collected", "pickup_code": order.pickup_code},
        format="json",
    )
    assert collected.status_code == 409  # « Retirée » n'a pas de sens pour une livraison


def test_retrait_en_boutique_n_a_pas_de_suivi_de_livraison(admin_api_client):
    point = PickupPoint.objects.get(code="BOUTIQUE-CENTRE")
    reference = (
        APIClient()
        .post("/api/v1/orders/", payload(VariantFactory(), pickup_point_id=point.pk), format="json")
        .json()["public_reference"]
    )
    order = Order.objects.get(public_reference=reference)
    staff = admin_api_client("GESTIONNAIRE_COMMANDES")
    for response in (
        staff.get(f"/api/v1/admin/orders/{order.pk}/shipment/"),
        staff.post(events_url(order), {"status": "in_transit"}),
    ):
        assert response.status_code == 409 and response.json()["error"]["code"] == "not_a_delivery"


def test_droits_sur_le_suivi(zone, admin_api_client):
    order, _ = create(VariantFactory(), zone)
    agent = admin_api_client("GESTIONNAIRE_COMMANDES")
    assert agent.get(f"/api/v1/admin/orders/{order.pk}/shipment/").status_code == 200
    catalogue = admin_api_client("GESTIONNAIRE_CATALOGUE")  # sans orders.view
    assert catalogue.get(f"/api/v1/admin/orders/{order.pk}/shipment/").status_code == 403
    assert catalogue.post(events_url(order), {"status": "preparing"}).status_code == 403


def test_historique_inalterable(zone):
    order, _ = create(VariantFactory(), zone)
    event = ShipmentEvent.objects.get(shipment__order=order)
    from apps.orders.models import DeletionForbidden

    with pytest.raises(DeletionForbidden):
        event.save()
    with pytest.raises(DeletionForbidden):
        ShipmentEvent.objects.all().delete()
    assert Shipment.objects.count() == 1
