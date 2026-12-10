"""Comptes clients : inscription, connexion, séparation client / personnel, mot de passe, espace /me/."""

import re

import pytest
from django.core import mail
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.tests.factories import TEST_PASSWORD
from apps.catalog.tests.factories import ProductImageFactory, VariantFactory
from apps.customers.models import CustomerProfile
from apps.orders.models import Order, PickupPoint
from apps.orders.tests.factories import make_order

pytestmark = pytest.mark.django_db

PASSWORD = "Campus-Yakro-2026"
REGISTER = {
    "email": "Awa.Kone@Exemple.ci",
    "password": PASSWORD,
    "first_name": "Awa",
    "last_name": "Koné",
    "phone": "07 01 02 03 04",
    "marketing_consent": True,
}


def register(client=None, **overrides):
    client = client or APIClient()
    return client.post("/api/v1/auth/register/", {**REGISTER, **overrides}, format="json")


def bearer(token):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    return client


@pytest.fixture
def session():
    body = register().json()
    return body


@pytest.fixture
def me(session):
    return bearer(session["access"])


# --- Inscription et connexion -----------------------------------------------------------------


def test_inscription_ouvre_une_session(session):
    assert set(session) == {"access", "refresh", "access_expires_in", "customer"}
    customer = session["customer"]
    assert customer["email"] == "awa.kone@exemple.ci"
    assert customer["phone"] == "+2250701020304"
    assert customer["marketing_consent"] is True and customer["marketing_consent_at"]
    assert customer["notification_preferences"] == {"email": True, "sms": False, "whatsapp": False}
    profile = CustomerProfile.objects.get(user__email="awa.kone@exemple.ci")
    assert not profile.user.is_staff


@pytest.mark.parametrize(
    "overrides, field",
    [
        ({"email": "pas-un-email"}, "email"),
        ({"password": "court"}, "password"),
        ({"password": "1234567890"}, "password"),  # uniquement des chiffres
        ({"phone": "123"}, "phone"),
        ({"first_name": "A"}, "first_name"),
    ],
)
def test_inscription_invalide(overrides, field):
    response = register(**overrides)
    assert response.status_code == 400
    assert field in response.json()["error"]["details"]


def test_inscription_email_deja_pris_y_compris_personnel(make_staff, session):
    assert register().status_code == 400  # même e-mail (casse différente)
    make_staff("ADMIN_GENERAL", email="agent@inphb.ci")
    response = register(email="AGENT@inphb.ci")
    assert response.status_code == 400 and "email" in response.json()["error"]["details"]


def test_connexion_et_message_generique(session, make_staff):
    client = APIClient()
    ok = client.post("/api/v1/auth/login/", {"email": "AWA.kone@exemple.ci", "password": PASSWORD})
    assert ok.status_code == 200 and ok.json()["customer"]["first_name"] == "Awa"
    assert ok["Cache-Control"] == "no-store"
    wrong = client.post("/api/v1/auth/login/", {"email": "awa.kone@exemple.ci", "password": "mauvais"})
    unknown = client.post("/api/v1/auth/login/", {"email": "personne@exemple.ci", "password": PASSWORD})
    # Un membre du personnel ne se connecte pas à l'espace client (et le message ne le révèle pas).
    make_staff("ADMIN_GENERAL", email="chef@inphb.ci")
    staff = client.post("/api/v1/auth/login/", {"email": "chef@inphb.ci", "password": TEST_PASSWORD})
    for response in (wrong, unknown, staff):
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "invalid_credentials"


# --- Séparation client / personnel ---------------------------------------------------------------


def test_jeton_client_refuse_par_l_administration(session):
    client = bearer(session["access"])
    assert client.get("/api/v1/admin/auth/me/").status_code == 401
    assert client.get("/api/v1/admin/orders/").status_code == 401
    refresh = APIClient().post("/api/v1/admin/auth/refresh/", {"refresh": session["refresh"]})
    assert refresh.status_code == 401


def test_jeton_personnel_refuse_par_l_espace_client(admin_api_client):
    staff = admin_api_client("ADMIN_GENERAL")
    assert staff.get("/api/v1/me/").status_code == 401


def test_espace_client_exige_une_session(api_client):
    assert api_client.get("/api/v1/me/").status_code == 401
    assert api_client.get("/api/v1/me/orders/").status_code == 401


# --- Sessions ----------------------------------------------------------------------------------


def test_rotation_et_deconnexion(session):
    client = APIClient()
    rotated = client.post("/api/v1/auth/refresh/", {"refresh": session["refresh"]}).json()
    assert {"access", "refresh"} <= set(rotated)
    # L'ancien refresh est révoqué après rotation.
    assert client.post("/api/v1/auth/refresh/", {"refresh": session["refresh"]}).status_code == 401
    assert bearer(rotated["access"]).get("/api/v1/me/").status_code == 200
    assert client.post("/api/v1/auth/logout/", {"refresh": rotated["refresh"]}).status_code == 204
    assert client.post("/api/v1/auth/refresh/", {"refresh": rotated["refresh"]}).status_code == 401


def test_fonctionnalite_desactivee(settings, api_client):
    settings.CUSTOMER_ACCOUNTS_ENABLED = False
    response = register()
    assert response.status_code == 404 and response.json()["error"]["code"] == "feature_disabled"
    assert api_client.get("/api/v1/app/config/").json()["features"]["customer_accounts"] is False


def test_fonctionnalite_annoncee(api_client):
    assert api_client.get("/api/v1/app/config/").json()["features"]["customer_accounts"] is True


# --- Mot de passe -----------------------------------------------------------------------------------


def test_mot_de_passe_oublie_complet(session, settings):
    settings.PUBLIC_WEB_BASE_URL = "https://boutique.test"
    client = APIClient()
    same = "Si un compte correspond à cette adresse, un e-mail de réinitialisation a été envoyé."
    unknown = client.post("/api/v1/auth/password-reset/", {"email": "inconnu@exemple.ci"})
    assert unknown.status_code == 200 and unknown.json()["detail"] == same and not mail.outbox
    known = client.post("/api/v1/auth/password-reset/", {"email": "awa.kone@exemple.ci"})
    assert known.json()["detail"] == same and len(mail.outbox) == 1
    link = re.search(
        r"https://boutique\.test/mot-de-passe-oublie/nouveau\?uid=(\S+)&token=(\S+)", mail.outbox[0].body
    )
    uid, token = link.groups()

    weak = client.post(
        "/api/v1/auth/password-reset/confirm/", {"uid": uid, "token": token, "new_password": "123"}
    )
    assert weak.status_code == 400
    new = "Nouveau-Mot-2026!"
    done = client.post(
        "/api/v1/auth/password-reset/confirm/", {"uid": uid, "token": token, "new_password": new}
    )
    assert done.status_code == 200
    # Lien à usage unique, anciennes sessions fermées, nouveau mot de passe actif.
    again = client.post(
        "/api/v1/auth/password-reset/confirm/", {"uid": uid, "token": token, "new_password": new}
    )
    assert again.status_code == 400 and again.json()["error"]["code"] == "invalid_token"
    assert bearer(session["access"]).get("/api/v1/me/").status_code == 401
    assert client.post("/api/v1/auth/refresh/", {"refresh": session["refresh"]}).status_code == 401
    assert (
        client.post("/api/v1/auth/login/", {"email": "awa.kone@exemple.ci", "password": new}).status_code
        == 200
    )


def test_reinitialisation_refusee_pour_le_personnel(make_staff):
    make_staff("ADMIN_GENERAL", email="chef@inphb.ci")
    APIClient().post("/api/v1/auth/password-reset/", {"email": "chef@inphb.ci"})
    assert not mail.outbox  # le personnel change son mot de passe dans l'admin


def test_changer_son_mot_de_passe(me, session):
    bad = me.post("/api/v1/me/change-password/", {"current_password": "x", "new_password": "Autre-Mot-2026!"})
    assert bad.status_code == 400
    ok = me.post(
        "/api/v1/me/change-password/", {"current_password": PASSWORD, "new_password": "Autre-Mot-2026!"}
    )
    assert ok.status_code == 200 and ok.json()["access"] != session["access"]
    assert me.get("/api/v1/me/").status_code == 401  # ancien jeton invalidé
    assert bearer(ok.json()["access"]).get("/api/v1/me/").status_code == 200


# --- Profil ------------------------------------------------------------------------------------


def test_modifier_son_profil(me):
    point = PickupPoint.objects.get(code="BOUTIQUE-CENTRE")
    body = me.patch(
        "/api/v1/me/",
        {
            "first_name": "  Awa  Marie ",
            "phone": "+225 05 06 07 08 09",
            "default_pickup_point": point.pk,
            "marketing_consent": False,
            "notification_preferences": {"sms": True},
        },
        format="json",
    ).json()
    assert body["first_name"] == "Awa Marie" and body["phone"] == "+2250506070809"
    assert body["default_pickup_point"] == point.pk
    assert body["marketing_consent"] is False and body["marketing_consent_at"] is None
    assert body["notification_preferences"] == {"email": True, "sms": True, "whatsapp": False}
    # L'e-mail ne se modifie pas par cette route.
    me.patch("/api/v1/me/", {"email": "autre@exemple.ci"}, format="json")
    assert me.get("/api/v1/me/").json()["email"] == "awa.kone@exemple.ci"
    assert me.patch("/api/v1/me/", {"phone": "12"}, format="json").status_code == 400


# --- Commandes et historique ---------------------------------------------------------------------


def _order_payload(variant):
    return {
        "customer": {"first_name": "Awa", "last_name": "Koné", "phone": "0701020304"},
        "pickup_point_id": PickupPoint.objects.get(code="BOUTIQUE-CENTRE").pk,
        "items": [{"variant_id": variant.pk, "quantity": 2}],
    }


def test_commande_rattachee_au_compte_connecte(me):
    variant = VariantFactory(stock_quantity=10)
    created = me.post("/api/v1/orders/", _order_payload(variant), format="json")
    assert created.status_code == 201
    order = Order.objects.get(public_reference=created.json()["public_reference"])
    assert order.customer.email == "awa.kone@exemple.ci"
    # Une commande invitée reste invitée, et un jeton expiré ou faux ne bloque jamais la commande.
    guest = APIClient().post("/api/v1/orders/", _order_payload(variant), format="json")
    assert Order.objects.get(public_reference=guest.json()["public_reference"]).customer is None
    broken = bearer("jeton.invalide.xyz").post("/api/v1/orders/", _order_payload(variant), format="json")
    assert broken.status_code == 201
    assert Order.objects.get(public_reference=broken.json()["public_reference"]).customer is None


def test_mes_commandes_et_isolement(me, session):
    variant = VariantFactory(stock_quantity=10, size="M")
    reference = me.post("/api/v1/orders/", _order_payload(variant), format="json").json()["public_reference"]
    other = make_order([(variant, 1, None)])  # commande d'une autre personne

    listing = me.get("/api/v1/me/orders/").json()
    assert listing["count"] == 1
    row = listing["results"][0]
    assert row["public_reference"] == reference and row["items_count"] == 2
    assert row["status_label"] == "En attente de validation"
    item = row["items"][0]
    assert item["quantity"] == 2 and item["product_slug"] == variant.product.slug
    assert "image_url" in item and row["fulfillment_method"] == "click_and_collect"
    detail = me.get(f"/api/v1/me/orders/{reference.lower()}/").json()
    assert detail["pickup_code"] and detail["items"][0]["quantity"] == 2
    assert detail["items"][0]["image_url"] is None  # produit sans photo
    assert me.get(f"/api/v1/me/orders/{other.public_reference}/").status_code == 404


def test_detail_de_commande_avec_photos(me):
    variant = VariantFactory(stock_quantity=10)
    ProductImageFactory(product=variant.product, is_main=True)
    reference = me.post("/api/v1/orders/", _order_payload(variant), format="json").json()["public_reference"]
    line = me.get(f"/api/v1/me/orders/{reference}/").json()["items"][0]
    assert line["image_url"].startswith("http://testserver/") and line["product_slug"] == variant.product.slug
    assert line["variant_id"] == variant.pk
    # Même photo dans le suivi public et la confirmation : l'acheteur reconnaît ses articles.
    public = APIClient().get(f"/api/v1/orders/{reference}/").json()["items"][0]
    assert public["image_url"] == line["image_url"]


def test_historique_de_consommation(me):
    variant = VariantFactory(stock_quantity=10, product__price_xof=5000)
    me.post("/api/v1/orders/", _order_payload(variant), format="json")
    history = me.get("/api/v1/me/purchase-history/").json()
    assert history["orders_count"] == 1 and history["total_ordered_xof"] == 10000
    assert history["average_order_xof"] == 10000
    assert len(history["monthly"]) == 12 and history["monthly"][-1]["total_xof"] == 10000
    assert history["products"][0]["quantity"] == 2 and history["products"][0]["still_available"]
    assert history["loyalty"] == {"collected_orders": 0, "next_reward": None}
    assert me.get("/api/v1/me/promo-codes/").json() == []


def test_historique_vide(me):
    history = me.get("/api/v1/me/purchase-history/").json()
    assert history["orders_count"] == 0 and history["average_order_xof"] is None
    assert history["first_order_at"] is None


# --- Données personnelles -----------------------------------------------------------------------


def test_export_de_mes_donnees(me):
    variant = VariantFactory(stock_quantity=5)
    me.post("/api/v1/orders/", _order_payload(variant), format="json")
    body = me.post("/api/v1/me/data-export/").json()
    assert body["export"]["account"]["email"] == "awa.kone@exemple.ci"
    assert len(body["export"]["orders"]) == 1


def test_suppression_du_compte(me):
    variant = VariantFactory(stock_quantity=5)
    reference = me.post("/api/v1/orders/", _order_payload(variant), format="json").json()["public_reference"]
    assert me.post("/api/v1/me/delete-account/", {"password": "faux"}).status_code == 400
    # Commande en cours : suppression refusée.
    blocked = me.post("/api/v1/me/delete-account/", {"password": PASSWORD})
    assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "orders_in_progress"

    now = timezone.now()
    Order.objects.filter(public_reference=reference).update(
        status="collected", ready_at=now, collected_at=now
    )
    assert me.post("/api/v1/me/delete-account/", {"password": PASSWORD}).status_code == 204
    order = Order.objects.get(public_reference=reference)
    assert order.customer is None and order.customer_last_name == "supprimé"
    assert not CustomerProfile.objects.exists()
    assert (
        APIClient()
        .post("/api/v1/auth/login/", {"email": "awa.kone@exemple.ci", "password": PASSWORD})
        .status_code
        == 401
    )


# --- Administration : clients ---------------------------------------------------------------------


def test_admin_liste_et_fiche_client(me, admin_api_client):
    variant = VariantFactory(stock_quantity=5, product__price_xof=4000)
    me.post("/api/v1/orders/", _order_payload(variant), format="json")
    register(email="second@exemple.ci", first_name="Yao", last_name="Kouassi", phone="0505050505")
    staff = admin_api_client("GESTIONNAIRE_COMMANDES")

    body = staff.get("/api/v1/admin/customers/", {"ordering": "-total_ordered_xof"}).json()
    assert body["count"] == 2
    assert body["results"][0]["email"] == "awa.kone@exemple.ci"
    assert body["results"][0]["total_ordered_xof"] == 8000 and body["results"][0]["orders_count"] == 1
    assert {"civility", "civility_label", "first_name", "last_name", "phone"} <= set(body["results"][0])
    assert staff.get("/api/v1/admin/customers/", {"search": "kouassi"}).json()["count"] == 1
    customer_id = body["results"][0]["id"]
    detail = staff.get(f"/api/v1/admin/customers/{customer_id}/").json()
    assert detail["customer"]["email"] == "awa.kone@exemple.ci"
    assert detail["history"]["orders_count"] == 1 and len(detail["orders"]) == 1
    assert "civility_label" in detail["customer"] and detail["addresses"] == []
    assert admin_api_client("GESTIONNAIRE_CATALOGUE").get("/api/v1/admin/customers/").status_code == 403
