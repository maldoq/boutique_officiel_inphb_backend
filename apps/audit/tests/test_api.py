"""Traçabilité : qui a fait quoi dans l'administration (GET /api/v1/admin/audit/)."""

import pytest
from django.utils import timezone

from apps.accounts.capabilities import ROLE_CAPABILITIES, ROLES
from apps.accounts.tests.factories import TEST_PASSWORD, UserFactory
from apps.audit.models import AuditLog
from apps.audit.services import log_action
from apps.boxes.services import create_box
from apps.catalog.tests.factories import ProductFactory

pytestmark = pytest.mark.django_db

URL = "/api/v1/admin/audit/"


@pytest.mark.parametrize("role", list(ROLES))
def test_permissions(admin_api_client, role):
    expected = 200 if "audit.view" in ROLE_CAPABILITIES[role] else 403
    client = admin_api_client(role)
    assert client.get(URL).status_code == expected
    assert client.get(f"{URL}options/").status_code == expected


def test_anonyme_401(api_client):
    assert api_client.get(URL).status_code == 401


def test_seulement_les_actions_du_personnel(admin_api_client, make_staff):
    product = ProductFactory(name="Polo")
    agent = make_staff("GESTIONNAIRE_CATALOGUE", first_name="Mariam", last_name="Ouattara")
    client_account = UserFactory(email="client@exemple.ci", is_staff=False)
    log_action(actor=agent, action="product.update", obj=product, changes={"name": ["Polo", "Polo vert"]})
    log_action(actor=client_account, action="order.status_change", obj=product)
    log_action(actor=None, action="product.create", obj=product)  # système
    body = admin_api_client("ADMIN_GENERAL").get(URL).json()
    assert body["count"] == 1
    entry = body["results"][0]
    assert entry["actor_name"] == "Mariam Ouattara" and entry["module"] == "Catalogue"
    assert entry["action_label"] == "A modifié le produit"
    assert entry["changes"] == [{"field": "name", "label": "nom", "before": "Polo", "after": "Polo vert"}]


def test_valeurs_lisibles(admin_api_client, make_staff):
    agent = make_staff("GESTIONNAIRE_CATALOGUE", first_name="Mariam", last_name="Ouattara")
    log_action(
        actor=agent,
        action="product.update",
        obj=ProductFactory(),
        changes={"is_active": [True, False], "short_description": [None, ""]},
    )
    log_action(
        actor=agent, action="staff.create", obj=agent, changes={"roles": [None, ["GESTIONNAIRE_COMMANDES"]]}
    )
    staff, product = admin_api_client("ADMIN_GENERAL").get(URL).json()["results"]
    assert [(c["before"], c["after"]) for c in product["changes"]] == [("oui", "non")]
    assert staff["changes"][0]["after"] == ROLES["GESTIONNAIRE_COMMANDES"].label


def test_filtres_et_options(admin_api_client, make_staff):
    agent = make_staff("GESTIONNAIRE_CATALOGUE", first_name="Mariam", last_name="Ouattara")
    admin = admin_api_client("ADMIN_GENERAL")
    log_action(actor=agent, action="product.update", obj=ProductFactory(name="Carnet"))
    create_box(data={"code": "BOX-ESA-01", "label": "Box ESA", "site": "ESA"}, user=admin.user)

    def count(**params):
        return admin.get(URL, params).json()["count"]

    assert count() == 3  # produit, box et son QR
    assert count(actor=agent.pk) == 1
    assert count(module="Boxes et QR codes") == 2
    assert count(search="carnet") == 1 and count(search="ouattara") == 1
    today = timezone.localdate().isoformat()
    assert count(date_from=today, date_to=today) == 3
    assert admin.get(URL, {"module": "Inconnu"}).status_code == 400
    assert admin.get(URL, {"date_from": "2026-12-31", "date_to": "2026-01-01"}).status_code == 400
    options = admin.get(f"{URL}options/").json()
    assert {a["id"] for a in options["actors"]} == {agent.pk, admin.user.pk}
    assert "Catalogue" in options["modules"]


def test_connexion_tracee(api_client, make_staff):
    user = make_staff("ADMIN_GENERAL", email="admin@exemple.ci")
    credentials = {"email": user.email, "password": TEST_PASSWORD}
    assert api_client.post("/api/v1/admin/auth/login/", credentials, format="json").status_code == 200
    assert AuditLog.objects.get(action="user.login").actor == user
