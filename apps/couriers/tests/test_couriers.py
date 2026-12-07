"""Livreurs : profils, file d'attente, prise en charge, répartition intelligente, espace livreur."""

from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.tokens import issue_tokens
from apps.audit.models import AuditLog
from apps.catalog.tests.factories import VariantFactory
from apps.core.models import SiteSettings
from apps.couriers.models import Courier, CourierAssignment
from apps.orders.models import CampusPlace, DeliveryZone, Order

pytestmark = pytest.mark.django_db

CUSTOMER = {"first_name": "Awa", "last_name": "Koné", "phone": "0701020304"}


@pytest.fixture
def site():
    site = SiteSettings.load()
    site.delivery_enabled = True
    site.save()
    return site


@pytest.fixture
def campus(site):
    zone = DeliveryZone.objects.create(code="CAMPUS-CENTRE", name="Campus Centre", kind="campus", fee_xof=500)
    CampusPlace.objects.create(zone=zone, name="Bibliothèque centrale")
    return zone


@pytest.fixture
def abidjan(site):
    return DeliveryZone.objects.create(code="ABIDJAN", name="Abidjan", kind="national", fee_xof=2500)


@pytest.fixture
def manager(admin_api_client):
    return admin_api_client("GESTIONNAIRE_COMMANDES")


def order(zone, *, affiliation="student", **delivery):
    body = {
        "customer": {**CUSTOMER, "affiliation": affiliation},
        "items": [{"variant_id": VariantFactory().pk, "quantity": 1}],
        "fulfillment_method": "delivery",
        "delivery": {"zone_id": zone.pk, **delivery},
    }
    response = APIClient().post("/api/v1/orders/", body, format="json")
    assert response.status_code == 201, response.json()
    return Order.objects.get(public_reference=response.json()["public_reference"])


def ready(manager, order_obj):
    response = manager.patch(
        f"/api/v1/admin/orders/{order_obj.pk}/status/", {"status": "ready_for_pickup"}, format="json"
    )
    assert response.status_code == 200, response.json()


def new_courier(manager, **extra):
    body = {
        "email": extra.pop("email", "koffi@exemple.ci"),
        "first_name": "Koffi",
        "last_name": "N'Guessan",
        "phone": "0700000101",
        "kind": "internal",
        "profile_type": "student",
        "vehicle": "bike",
        **extra,
    }
    response = manager.post("/api/v1/admin/delivery/couriers/", body, format="json")
    assert response.status_code == 201, response.json()
    return response.json()


def courier_client(courier_id, available=True):
    courier = Courier.objects.get(pk=courier_id)
    user = courier.user
    user.must_change_password = False
    user.save()
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {issue_tokens(user)['access']}")
    if available:
        assert (
            client.patch("/api/v1/admin/courier/me/", {"is_available": True}, format="json").status_code
            == 200
        )
    return client


# --- Commande : profil du client et campus ------------------------------------------------------


def test_campus_reserve_aux_internes_et_chambre_obligatoire(campus):
    body = {
        "customer": {**CUSTOMER, "affiliation": "external"},
        "items": [{"variant_id": VariantFactory().pk, "quantity": 1}],
        "fulfillment_method": "delivery",
        "delivery": {"zone_id": campus.pk, "room_code": "G72"},
    }
    refused = APIClient().post("/api/v1/orders/", body, format="json")
    assert refused.json()["error"]["code"] == "campus_delivery_restricted"
    body["customer"]["affiliation"] = "student"
    body["delivery"] = {"zone_id": campus.pk}
    missing = APIClient().post("/api/v1/orders/", body, format="json")
    assert missing.status_code == 400 and "room_code" in str(missing.json())
    created = order(campus, room_code=" g 72 ")
    assert created.shipment.room_code == "G72" and created.shipment.city == "Yamoussoukro"
    assert created.customer_affiliation == "student"
    place = campus.places.get()
    at_place = order(campus, affiliation="staff", campus_place_id=place.pk)
    assert at_place.shipment.campus_place == place and at_place.shipment.landmark == place.name


def test_chambre_mal_formee_refusee(campus):
    body = {
        "customer": {**CUSTOMER, "affiliation": "student"},
        "items": [{"variant_id": VariantFactory().pk, "quantity": 1}],
        "fulfillment_method": "delivery",
        "delivery": {"zone_id": campus.pk, "room_code": "chambre 12"},
    }
    assert APIClient().post("/api/v1/orders/", body, format="json").status_code == 400


def test_familles_de_zones_activables_separement(campus, abidjan, site, api_client):
    config = api_client.get("/api/v1/app/config/").json()
    assert config["features"]["delivery"] is True
    kinds = {z["kind"] for z in config["delivery_zones"]}
    assert kinds == {"campus", "national"}
    site.campus_delivery_enabled = False
    site.save()
    zones = api_client.get("/api/v1/app/config/").json()["delivery_zones"]
    assert [z["code"] for z in zones] == ["ABIDJAN"]
    site.delivery_enabled = False
    site.save()
    config = api_client.get("/api/v1/app/config/").json()
    assert config["delivery_zones"] == [] and config["features"]["delivery"] is False


def test_reglages_depuis_l_admin(manager, admin_api_client):
    response = manager.patch("/api/v1/admin/delivery/settings/", {"delivery_enabled": True}, format="json")
    assert response.status_code == 200 and response.json()["delivery_enabled"] is True
    assert SiteSettings.load().delivery_enabled is True
    assert AuditLog.objects.filter(action="delivery.settings").exists()
    viewer = admin_api_client("STATS_AUDIT", email="stats@exemple.ci")
    assert viewer.get("/api/v1/admin/delivery/settings/").status_code == 200
    assert viewer.patch("/api/v1/admin/delivery/settings/", {"delivery_enabled": False}).status_code == 403


# --- Profils livreurs ---------------------------------------------------------------------------


def test_creation_livreur_interne_et_externe(manager, campus, abidjan):
    data = new_courier(manager, zones=[campus.pk])
    assert data["temporary_password"] and data["kind"] == "internal"
    courier = Courier.objects.get(pk=data["id"])
    assert courier.user.is_staff and courier.user.must_change_password
    assert list(courier.user.groups.values_list("name", flat=True)) == ["LIVREUR"]
    # Interne : pas de zone hors campus ; externe : période obligatoire et profil cohérent.
    wrong = manager.post(
        "/api/v1/admin/delivery/couriers/",
        {
            "email": "x@exemple.ci",
            "first_name": "Xa",
            "last_name": "Yo",
            "phone": "0700000109",
            "kind": "internal",
            "profile_type": "agent",
            "vehicle": "foot",
            "zones": [abidjan.pk],
        },
        format="json",
    )
    assert wrong.status_code == 400 and "zones" in wrong.json()["error"]["details"]
    no_period = manager.post(
        "/api/v1/admin/delivery/couriers/",
        {
            "email": "e@exemple.ci",
            "first_name": "Ex",
            "last_name": "Press",
            "phone": "0700000110",
            "kind": "external",
            "profile_type": "independent",
            "vehicle": "motorbike",
        },
        format="json",
    )
    assert no_period.status_code == 400 and "active_until" in no_period.json()["error"]["details"]
    external = new_courier(
        manager,
        email="ext@exemple.ci",
        kind="external",
        profile_type="company",
        company_name="Express CI",
        vehicle="motorbike",
        active_until=str(timezone.localdate() + timedelta(days=30)),
    )
    assert external["period_state"] == "current" and external["can_work"] is True


def test_livreur_hors_periode_ne_peut_pas_travailler(manager, abidjan):
    data = new_courier(
        manager,
        kind="external",
        profile_type="independent",
        vehicle="motorbike",
        active_from=str(timezone.localdate() - timedelta(days=30)),
        active_until=str(timezone.localdate() - timedelta(days=1)),
    )
    client = courier_client(data["id"], available=False)
    response = client.patch("/api/v1/admin/courier/me/", {"is_available": True}, format="json")
    assert response.status_code == 403 and response.json()["error"]["code"] == "courier_expired"


def test_espace_livreur_ferme_au_reste_du_personnel(manager, admin_api_client):
    assert manager.get("/api/v1/admin/courier/queue/").status_code == 403
    data = new_courier(manager)
    client = courier_client(data["id"], available=False)
    assert client.get("/api/v1/admin/orders/").status_code == 403
    assert client.get("/api/v1/admin/delivery/board/").status_code == 403


# --- File d'attente et prise en charge ---------------------------------------------------------


def test_file_puis_prise_puis_livraison_avec_code(manager, campus):
    first = order(campus, room_code="G72")
    ready(manager, first)
    data = new_courier(manager)
    client = courier_client(data["id"])
    queue = client.get("/api/v1/admin/courier/queue/").json()
    assert [card["public_reference"] for card in queue] == [first.public_reference]
    assert "recipient_phone" not in queue[0] and queue[0]["room_code"] == "G72"

    claimed = client.post(f"/api/v1/admin/courier/deliveries/{first.pk}/claim/")
    assert claimed.status_code == 200 and claimed.json()["recipient_phone"]
    assert client.get("/api/v1/admin/courier/queue/").json() == []
    first.shipment.refresh_from_db()
    assert first.shipment.status == "assigned" and first.shipment.courier_name == "Koffi N'Guessan"

    assert client.post(f"/api/v1/admin/courier/deliveries/{first.pk}/pickup/").status_code == 200
    first.refresh_from_db()
    assert first.status == "shipped"
    bad = client.post(f"/api/v1/admin/courier/deliveries/{first.pk}/deliver/", {"code": "ZZZZZZ"})
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "invalid_delivery_code"
    done = client.post(f"/api/v1/admin/courier/deliveries/{first.pk}/deliver/", {"code": first.pickup_code})
    assert done.status_code == 200
    first.refresh_from_db()
    assert first.status == "delivered"
    assignment = CourierAssignment.objects.get()
    assert assignment.completed_at and assignment.picked_up_at and assignment.mode == "claimed"
    mine = client.get("/api/v1/admin/courier/deliveries/").json()
    assert mine["active"] == [] and mine["done"][0]["public_reference"] == first.public_reference


def test_deux_livreurs_ne_prennent_pas_la_meme_commande(manager, campus):
    target = order(campus, room_code="G72")
    ready(manager, target)
    one = courier_client(new_courier(manager)["id"])
    two = courier_client(new_courier(manager, email="awa@exemple.ci", phone="0700000102")["id"])
    assert one.post(f"/api/v1/admin/courier/deliveries/{target.pk}/claim/").status_code == 200
    late = two.post(f"/api/v1/admin/courier/deliveries/{target.pk}/claim/")
    assert late.status_code == 409 and late.json()["error"]["code"] == "already_assigned"
    assert two.post(f"/api/v1/admin/courier/deliveries/{target.pk}/pickup/").status_code == 403


def test_livreur_externe_ne_voit_pas_le_campus(manager, campus, abidjan):
    ready(manager, order(campus, room_code="G72"))
    city = order(abidjan, affiliation="external", city="Abidjan", landmark="Carrefour Cocody")
    ready(manager, city)
    external = new_courier(
        manager,
        email="ext@exemple.ci",
        kind="external",
        profile_type="independent",
        vehicle="motorbike",
        active_until=str(timezone.localdate() + timedelta(days=30)),
    )
    client = courier_client(external["id"])
    assert [c["public_reference"] for c in client.get("/api/v1/admin/courier/queue/").json()] == [
        city.public_reference
    ]


def test_liberer_remet_dans_la_file(manager, campus):
    target = order(campus, room_code="G72")
    ready(manager, target)
    client = courier_client(new_courier(manager)["id"])
    client.post(f"/api/v1/admin/courier/deliveries/{target.pk}/claim/")
    assert client.post(f"/api/v1/admin/courier/deliveries/{target.pk}/release/", {}).status_code == 400
    assert (
        client.post(
            f"/api/v1/admin/courier/deliveries/{target.pk}/release/", {"reason": "Crevaison"}
        ).status_code
        == 200
    )
    target.shipment.refresh_from_db()
    assert target.shipment.status == "ready" and target.shipment.courier_name == ""
    assert len(client.get("/api/v1/admin/courier/queue/").json()) == 1
    assert CourierAssignment.objects.get().release_reason == "Crevaison"


def test_annulation_libere_le_livreur(manager, campus, django_capture_on_commit_callbacks):
    target = order(campus, room_code="G72")
    ready(manager, target)
    client = courier_client(new_courier(manager)["id"])
    client.post(f"/api/v1/admin/courier/deliveries/{target.pk}/claim/")
    with django_capture_on_commit_callbacks(execute=True):
        manager.patch(
            f"/api/v1/admin/orders/{target.pk}/status/",
            {"status": "cancelled", "reason": "Client injoignable"},
            format="json",
        )
    assert CourierAssignment.objects.get().released_at is not None


# --- Administration : affectation et répartition -----------------------------------------------


def test_tableau_de_bord_et_affectation_par_l_admin(manager, campus):
    target = order(campus, room_code="G72")
    ready(manager, target)
    data = new_courier(manager)
    courier_client(data["id"])
    board = manager.get("/api/v1/admin/delivery/board/").json()
    assert board["counts"]["queue"] == 1 and board["counts"]["couriers_available"] == 1
    card = board["queue"][0]
    assert card["items_count"] == sum(i["quantity"] for i in card["items"])  # articles avec photo
    assert set(card["items"][0]) == {"product_name", "variant_label", "quantity", "image_url"}
    assert board["counts"]["in_progress"] == 0 and board["in_progress"] == []
    suggestion = board["queue"][0]["suggestions"][0]
    assert suggestion["courier"]["id"] == data["id"] and suggestion["reasons"]
    card = manager.post(
        f"/api/v1/admin/delivery/shipments/{target.pk}/assign/", {"courier_id": data["id"]}, format="json"
    ).json()
    assert card["courier"]["id"] == data["id"] and card["assignment"]["mode"] == "assigned"
    board = manager.get("/api/v1/admin/delivery/board/").json()
    assert board["counts"]["queue"] == 0 and board["counts"]["in_progress"] == 1
    row = next(c for c in board["couriers"] if c["id"] == data["id"])
    assert row["deliveries"] == [target.public_reference] and row["open_deliveries"] == 1


def test_reaffectation_en_cours_de_route(manager, campus):
    target = order(campus, room_code="G72")
    ready(manager, target)
    one = new_courier(manager)
    two = new_courier(manager, email="awa@exemple.ci", phone="0700000102")
    client = courier_client(one["id"])
    client.post(f"/api/v1/admin/courier/deliveries/{target.pk}/claim/")
    client.post(f"/api/v1/admin/courier/deliveries/{target.pk}/pickup/")
    response = manager.post(
        f"/api/v1/admin/delivery/shipments/{target.pk}/assign/",
        {"courier_id": two["id"], "reason": "Moto en panne"},
        format="json",
    )
    assert response.status_code == 200 and response.json()["courier"]["id"] == two["id"]
    assert CourierAssignment.objects.filter(released_at__isnull=True).get().courier_id == two["id"]


def test_repartition_automatique_equilibre_et_groupe(manager, campus):
    one = new_courier(manager, max_active_deliveries=2)
    two = new_courier(manager, email="awa@exemple.ci", phone="0700000102", max_active_deliveries=2)
    courier_client(one["id"])
    courier_client(two["id"])
    orders = [order(campus, room_code=code) for code in ("G72", "G15", "B104")]
    for item in orders:
        ready(manager, item)
    result = manager.post("/api/v1/admin/delivery/shipments/dispatch/").json()
    assert len(result["assigned"]) == 3 and result["waiting"] == []
    by_ref = {row["public_reference"]: row["courier_id"] for row in result["assigned"]}
    # Les deux chambres du bâtiment G vont au même livreur (tournée groupée), B104 à l'autre.
    assert by_ref[orders[0].public_reference] == by_ref[orders[1].public_reference]
    assert by_ref[orders[2].public_reference] != by_ref[orders[0].public_reference]


def test_repartition_automatique_a_la_mise_en_file(manager, campus, site, django_capture_on_commit_callbacks):
    site.auto_dispatch_enabled = True
    site.save()
    data = new_courier(manager)
    courier_client(data["id"])
    target = order(campus, room_code="G72")
    with django_capture_on_commit_callbacks(execute=True):
        ready(manager, target)
    assignment = CourierAssignment.objects.get()
    assert assignment.courier_id == data["id"] and assignment.mode == "auto"


def test_capacite_maximale_respectee(manager, campus):
    data = new_courier(manager, max_active_deliveries=1)
    client = courier_client(data["id"])
    first, second = order(campus, room_code="G72"), order(campus, room_code="G73")
    ready(manager, first)
    ready(manager, second)
    assert client.post(f"/api/v1/admin/courier/deliveries/{first.pk}/claim/").status_code == 200
    full = client.post(f"/api/v1/admin/courier/deliveries/{second.pk}/claim/")
    assert full.status_code == 409 and full.json()["error"]["code"] == "courier_unavailable"


def test_profil_client_connecte(api_client):
    response = api_client.post(
        "/api/v1/auth/register/",
        {
            "email": "etudiant@exemple.ci",
            "password": "Motdepasse-Solide-2026",
            "first_name": "Awa",
            "last_name": "Koné",
            "phone": "0701020304",
            "affiliation": "student",
            "student_number": "21inp00123",
            "default_room_code": "g72",
        },
        format="json",
    )
    assert response.status_code == 201, response.json()
    customer = response.json()["customer"]
    assert customer["affiliation"] == "student" and customer["default_room_code"] == "G72"
    assert customer["student_number"] == "21INP00123"
