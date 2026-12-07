"""La matrice des rôles doit correspondre exactement au tableau C.6 de la spécification."""

import pytest
from django.contrib.auth.models import AnonymousUser, Group
from django.core.management import call_command

from apps.accounts.capabilities import (
    ALL_CAPABILITIES,
    ROLE_CAPABILITIES,
    ROLES,
    admin_caps,
    user_capabilities,
    user_roles,
)

ROLE_COLUMNS = [
    "ADMIN_GENERAL",
    "RESPONSABLE_BOUTIQUE",
    "GESTIONNAIRE_CATALOGUE",
    "GESTIONNAIRE_COMMANDES",
    "MARKETING",
    "STATS_AUDIT",
    "LIVREUR",
]

# Recopie indépendante du tableau C.6 (une ligne par capacité, une colonne par rôle).
C6_MATRIX = {
    "catalog.view": "1111110",
    "catalog.manage": "1110000",
    "stock.view": "1111010",
    "stock.manage": "1110000",
    "orders.view": "1101010",
    "orders.manage": "1101000",
    "pickup.manage": "1100000",
    "boxes.view": "1100110",
    "boxes.manage": "1100100",
    "tracking.view": "1100110",
    "analytics.view": "1100110",
    "analytics.export": "1100110",
    "promotions.manage": "1100100",
    "content.manage": "1100100",
    "payments.view": "1101010",
    "users.manage": "1000000",
    "audit.view": "1100010",
    "settings.manage": "1100000",
    # Livraisons (extension du tableau C.6) : suivi, gestion, espace livreur.
    "delivery.view": "1101010",
    "delivery.manage": "1101000",
    # Avis clients : modération et réponses.
    "reviews.manage": "1100100",
    "courier.panel": "0000001",
}


def test_matrice_identique_au_tableau_c6():
    assert set(C6_MATRIX) == set(ALL_CAPABILITIES)
    assert list(ROLES) == ROLE_COLUMNS
    for capability, row in C6_MATRIX.items():
        for role, allowed in zip(ROLE_COLUMNS, row, strict=True):
            assert (capability in ROLE_CAPABILITIES[role]) is (allowed == "1"), (role, capability)


@pytest.mark.django_db
def test_union_des_roles(make_staff):
    user = make_staff("GESTIONNAIRE_CATALOGUE", "MARKETING")
    assert user_roles(user) == ["GESTIONNAIRE_CATALOGUE", "MARKETING"]
    assert (
        user_capabilities(user)
        == ROLE_CAPABILITIES["GESTIONNAIRE_CATALOGUE"] | ROLE_CAPABILITIES["MARKETING"]
    )


@pytest.mark.django_db
def test_superutilisateur_a_toutes_les_capacites(make_staff):
    assert user_capabilities(make_staff(is_superuser=True)) == frozenset(ALL_CAPABILITIES)


@pytest.mark.django_db
def test_sans_role_aucune_capacite_et_groupe_inconnu_ignore(make_staff):
    user = make_staff()
    user.groups.add(Group.objects.create(name="GROUPE_LIBRE"))
    assert user_roles(user) == []
    assert user_capabilities(user) == frozenset()


@pytest.mark.django_db
def test_compte_inactif_ou_anonyme_sans_capacite(make_staff):
    assert user_capabilities(make_staff("ADMIN_GENERAL", is_active=False)) == frozenset()
    assert user_capabilities(AnonymousUser()) == frozenset()


def test_admin_caps():
    caps = admin_caps("catalog.view", "catalog.manage")
    assert caps["GET"] == caps["HEAD"] == caps["OPTIONS"] == "catalog.view"
    assert caps["POST"] == caps["PUT"] == caps["PATCH"] == caps["DELETE"] == "catalog.manage"
    with pytest.raises(ValueError):
        admin_caps("catalog.view", "inconnue.manage")


@pytest.mark.django_db
def test_setup_roles_idempotent():
    call_command("setup_roles", stdout=None)
    call_command("setup_roles", stdout=None)
    assert sorted(Group.objects.values_list("name", flat=True)) == sorted(ROLE_COLUMNS)
