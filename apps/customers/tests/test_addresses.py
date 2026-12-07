"""Inscription en plusieurs étapes : civilité, téléphone international, adresses multiples et précises."""

import pytest
from rest_framework.test import APIClient

from apps.customers.models import MAX_ADDRESSES, CustomerAddress
from apps.orders.models import CampusPlace, DeliveryZone

pytestmark = pytest.mark.django_db

BASE = {
    "email": "awa.kone@exemple.ci",
    "password": "Campus-Yakro-2026",
    "civility": "mme",
    "first_name": "Awa",
    "last_name": "Koné",
    "phone": "07 01 02 03 04",
    "affiliation": "student",
}
CITY = {
    "label": "Maison",
    "kind": "city",
    "city": "Abidjan",
    "district": "Cocody",
    "landmark": "Derrière la pharmacie",
}
ROOM = {"label": "Ma chambre", "kind": "campus", "room_code": "g 72"}


def register(**overrides):
    return APIClient().post("/api/v1/auth/register/", {**BASE, **overrides}, format="json")


def client_for(body):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {body['access']}")
    return client


def test_inscription_avec_civilite_et_adresses():
    response = register(addresses=[CITY, ROOM])
    assert response.status_code == 201
    customer = response.json()["customer"]
    assert customer["civility"] == "mme" and customer["civility_label"] == "Madame"
    me = client_for(response.json())
    addresses = me.get("/api/v1/me/addresses/").json()
    assert [a["label"] for a in addresses] == ["Maison", "Ma chambre"]
    assert addresses[0]["is_default"] is True and addresses[1]["is_default"] is False
    assert addresses[1]["room_code"] == "G72"
    assert addresses[0]["summary"] == "Cocody, Abidjan — Derrière la pharmacie"


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("07 01 02 03 04", "+2250701020304"),
        ("+33 6 12 34 56 78", "+33612345678"),
        ("0033 6 12 34 56 78", "+33612345678"),
        ("+1 (514) 555-0199", "+15145550199"),
        ("+221 77 123 45 67", "+221771234567"),
    ],
)
def test_telephone_de_tous_les_pays(raw, expected):
    response = register(phone=raw)
    assert response.status_code == 201, response.json()
    assert response.json()["customer"]["phone"] == expected


def test_telephone_sans_indicatif_invalide():
    details = register(phone="6 12 34 56").json()["error"]["details"]
    assert "indicatif" in details["phone"][0]


@pytest.mark.parametrize(
    "address, field",
    [
        ({"label": "Ville", "kind": "city", "city": "Abidjan"}, "landmark"),
        ({"label": "Ville", "kind": "city", "district": "Cocody"}, "city"),
        ({"label": "Campus", "kind": "campus"}, "room_code"),
        ({"label": "Campus", "kind": "campus", "room_code": "pas une chambre"}, "room_code"),
        ({"label": "", "kind": "city", "city": "Abidjan", "landmark": "Marché"}, "label"),
    ],
)
def test_adresse_imprecise_refusee(address, field):
    response = register(addresses=[address])
    assert response.status_code == 400
    assert field in str(response.json()["error"]["details"])


def test_gerer_ses_adresses_apres_inscription():
    me = client_for(register().json())
    assert me.get("/api/v1/me/addresses/").json() == []

    zone = DeliveryZone.objects.create(code="CAMPUS", name="Campus", kind="campus", fee_xof=500)
    place = CampusPlace.objects.create(zone=zone, name="Bibliothèque centrale")
    first = me.post("/api/v1/me/addresses/", CITY, format="json")
    assert first.status_code == 201 and first.json()["is_default"] is True
    second = me.post(
        "/api/v1/me/addresses/",
        {"label": "Bibliothèque", "kind": "campus", "zone": zone.pk, "campus_place": place.pk},
        format="json",
    ).json()
    assert second["campus_place_name"] == "Bibliothèque centrale" and second["is_default"] is False

    # Zone incohérente avec le type d'adresse.
    national = DeliveryZone.objects.create(code="ABJ", name="Abidjan", kind="national", fee_xof=2500)
    wrong = me.patch(f"/api/v1/me/addresses/{second['id']}/", {"zone": national.pk}, format="json")
    assert wrong.status_code == 400

    promoted = me.patch(f"/api/v1/me/addresses/{second['id']}/", {"is_default": True}, format="json").json()
    assert promoted["is_default"] is True
    assert CustomerAddress.objects.filter(is_default=True).count() == 1

    edited = me.patch(
        f"/api/v1/me/addresses/{first.json()['id']}/", {"landmark": "Face au lycée"}, format="json"
    )
    assert edited.json()["landmark"] == "Face au lycée"

    assert me.delete(f"/api/v1/me/addresses/{second['id']}/").status_code == 204
    remaining = me.get("/api/v1/me/addresses/").json()
    assert len(remaining) == 1 and remaining[0]["is_default"] is True  # la principale passe à la suivante


def test_adresses_privees_et_limitees():
    awa = client_for(register(addresses=[CITY]).json())
    koffi = client_for(register(email="koffi@exemple.ci", first_name="Koffi").json())
    address_id = awa.get("/api/v1/me/addresses/").json()[0]["id"]
    assert (
        koffi.patch(f"/api/v1/me/addresses/{address_id}/", {"label": "x"}, format="json").status_code == 404
    )
    assert koffi.delete(f"/api/v1/me/addresses/{address_id}/").status_code == 404

    for i in range(MAX_ADDRESSES - 1):
        assert awa.post("/api/v1/me/addresses/", {**CITY, "label": f"A{i}"}, format="json").status_code == 201
    over = awa.post("/api/v1/me/addresses/", CITY, format="json")
    assert over.status_code == 400 and over.json()["error"]["code"] == "too_many_addresses"
    assert len(awa.post("/api/v1/me/data-export/").json()["export"]["addresses"]) == MAX_ADDRESSES


def test_modifier_sa_civilite():
    me = client_for(register().json())
    assert me.patch("/api/v1/me/", {"civility": "m"}, format="json").json()["civility_label"] == "Monsieur"
    assert me.patch("/api/v1/me/", {"civility": "dr"}, format="json").status_code == 400
