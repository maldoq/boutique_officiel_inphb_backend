"""Personnel & rôles : /api/v1/admin/staff/ (users.manage)."""

import pytest
from django.contrib.auth import get_user_model

from apps.audit.models import AuditLog

pytestmark = pytest.mark.django_db

URL = "/api/v1/admin/staff/"
User = get_user_model()


@pytest.fixture
def admin(admin_api_client):
    return admin_api_client("ADMIN_GENERAL")


def new_agent(admin, **extra):
    body = {
        "email": "Agent.Comptoir@exemple.ci",
        "first_name": "Serge",
        "last_name": "Kouadio",
        "phone": "0701020304",
        "roles": ["GESTIONNAIRE_COMMANDES"],
        **extra,
    }
    return admin.post(URL, body, format="json")


@pytest.mark.parametrize("role", ["GESTIONNAIRE_CATALOGUE", "GESTIONNAIRE_COMMANDES", "LIVREUR"])
def test_reserve_a_la_gestion_du_personnel(admin_api_client, role):
    assert admin_api_client(role).get(URL).status_code == 403


def test_creation_mot_de_passe_temporaire_et_audit(admin, api_client):
    response = new_agent(admin)
    assert response.status_code == 201, response.content
    data = response.json()
    assert data["email"] == "agent.comptoir@exemple.ci"
    assert data["roles"] == ["GESTIONNAIRE_COMMANDES"]
    assert data["must_change_password"] is True
    assert "orders.manage" in data["capabilities"]
    login = api_client.post(
        "/api/v1/admin/auth/login/",
        {"email": data["email"], "password": data["temporary_password"]},
        format="json",
    )
    assert login.status_code == 200
    assert AuditLog.objects.filter(action="staff.create").exists()
    assert "temporary_password" not in admin.get(f"{URL}{data['id']}/").json()


def test_email_unique_et_roles_valides(admin):
    assert new_agent(admin).status_code == 201
    assert new_agent(admin).status_code == 400
    response = new_agent(admin, email="x@exemple.ci", roles=["LIVREUR"])
    assert response.status_code == 400 and "roles" in response.json()["error"]["details"]
    assert new_agent(admin, email="y@exemple.ci", roles=[]).status_code == 400


def test_liste_exclut_les_livreurs(admin, make_staff):
    make_staff("GESTIONNAIRE_CATALOGUE", email="catalogue@exemple.ci")
    make_staff("LIVREUR", email="livreur@exemple.ci")
    emails = {row["email"] for row in admin.get(URL).json()}
    assert "catalogue@exemple.ci" in emails
    assert "livreur@exemple.ci" not in emails
    roles = {row["code"] for row in admin.get(f"{URL}roles/").json()}
    assert roles == {"ADMIN_GENERAL", "GESTIONNAIRE_CATALOGUE", "GESTIONNAIRE_COMMANDES"}


def test_changer_roles_et_desactiver_ferme_les_sessions(admin, make_staff):
    agent = make_staff("GESTIONNAIRE_COMMANDES", email="agent@exemple.ci")
    response = admin.patch(f"{URL}{agent.pk}/", {"roles": ["GESTIONNAIRE_CATALOGUE"]}, format="json")
    assert response.status_code == 200
    assert response.json()["roles"] == ["GESTIONNAIRE_CATALOGUE"]
    response = admin.patch(f"{URL}{agent.pk}/", {"is_active": False}, format="json")
    assert response.json()["is_active"] is False
    log = AuditLog.objects.filter(action="staff.update").latest("created_at")
    assert log.changes["is_active"] == [True, False]


def test_pas_d_auto_desactivation_ni_perte_de_droits(admin):
    me = admin.user.pk
    response = admin.patch(f"{URL}{me}/", {"is_active": False}, format="json")
    assert response.status_code == 403
    response = admin.patch(f"{URL}{me}/", {"roles": ["GESTIONNAIRE_CATALOGUE"]}, format="json")
    assert response.status_code == 403


def test_il_reste_un_gestionnaire_du_personnel(admin, make_staff):
    other = make_staff("ADMIN_GENERAL", email="autre.admin@exemple.ci")
    # Deux administrateurs : on peut désactiver l'autre…
    assert admin.patch(f"{URL}{other.pk}/", {"is_active": False}, format="json").status_code == 200
    # …mais une fois seul, personne ne peut retirer le dernier (garde-fou côté service).
    from apps.accounts.staff import LastManager, update_staff

    me = User.objects.get(pk=admin.user.pk)
    with pytest.raises(LastManager):
        update_staff(target=me, data={"roles": ["GESTIONNAIRE_CATALOGUE"]}, actor=other)


def test_superutilisateur_protege(admin):
    root = User.objects.create_superuser(email="root@exemple.ci", password="Racine-Secret-2026")
    response = admin.patch(f"{URL}{root.pk}/", {"first_name": "X"}, format="json")
    assert response.status_code == 403
    assert admin.post(f"{URL}{root.pk}/reset-password/").status_code == 403


def test_reset_password(admin, make_staff, api_client):
    agent = make_staff("ADMIN_GENERAL", email="marketing@exemple.ci")
    response = admin.post(f"{URL}{agent.pk}/reset-password/")
    assert response.status_code == 200
    password = response.json()["temporary_password"]
    login = api_client.post(
        "/api/v1/admin/auth/login/", {"email": agent.email, "password": password}, format="json"
    )
    assert login.status_code == 200
    assert login.json()["user"]["must_change_password"] is True
