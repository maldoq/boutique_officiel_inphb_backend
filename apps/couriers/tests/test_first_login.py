"""Première connexion d'un livreur : parcours suivi par l'application mobile."""

import pytest
from rest_framework.test import APIClient

from apps.accounts.capabilities import LIVREUR
from apps.couriers.models import Courier

pytestmark = pytest.mark.django_db

API = "/api/v1/admin"
TEMPORARY = "Provisoire-Livreur-26"
PERSONAL = "Mon-Mot-Perso-2026!"


def test_courier_changes_temporary_password_then_works(make_staff):
    user = make_staff(LIVREUR, email="premier.livreur@exemple.ci", must_change_password=True)
    user.set_password(TEMPORARY)
    user.save()
    Courier.objects.create(user=user)
    client = APIClient()
    login = client.post(f"{API}/auth/login/", {"email": user.email, "password": TEMPORARY}, format="json")
    assert login.status_code == 200 and login.data["user"]["must_change_password"] is True

    client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")
    for path in ("me", "queue", "deliveries"):
        refused = client.get(f"{API}/courier/{path}/")
        assert refused.status_code == 403
        assert refused.data["error"]["code"] == "password_change_required"

    changed = client.post(
        f"{API}/auth/change-password/",
        {"current_password": TEMPORARY, "new_password": PERSONAL},
        format="json",
    )
    assert changed.status_code == 200 and changed.data["user"]["must_change_password"] is False

    # L'ancienne session est fermée : seule celle de la réponse peut être renouvelée.
    anonymous = APIClient()
    old = anonymous.post(f"{API}/auth/refresh/", {"refresh": login.data["refresh"]}, format="json")
    new = anonymous.post(f"{API}/auth/refresh/", {"refresh": changed.data["refresh"]}, format="json")
    assert (old.status_code, new.status_code) == (401, 200)

    client.credentials(HTTP_AUTHORIZATION=f"Bearer {changed.data['access']}")
    for path in ("me", "queue", "deliveries"):
        assert client.get(f"{API}/courier/{path}/").status_code == 200
