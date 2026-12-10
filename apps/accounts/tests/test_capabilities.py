"""La matrice des rôles doit correspondre exactement au tableau C.6 de la spécification."""

import importlib

import pytest
from django.apps import apps as django_apps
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
    "GESTIONNAIRE_CATALOGUE",
    "GESTIONNAIRE_COMMANDES",
    "LIVREUR",
]

# Recopie indépendante du tableau C.6 après la fusion des rôles (Responsable boutique, Marketing et
# Statistiques et audit → Administrateur général) : une ligne par capacité, une colonne par rôle.
C6_MATRIX = {
    "catalog.view": "1110",
    "catalog.manage": "1100",
    "stock.view": "1110",
    "stock.manage": "1100",
    "orders.view": "1010",
    "orders.manage": "1010",
    "pickup.manage": "1000",
    "boxes.view": "1000",
    "boxes.manage": "1000",
    "analytics.view": "1000",
    "analytics.export": "1000",
    "promotions.manage": "1000",
    "content.manage": "1000",
    "payments.view": "1010",
    "users.manage": "1000",
    "audit.view": "1000",
    "settings.manage": "1000",
    "delivery.view": "1010",
    "delivery.manage": "1010",
    "reviews.manage": "1000",
    "courier.panel": "0001",
}


def test_matrice_identique_au_tableau_c6():
    assert set(C6_MATRIX) == set(ALL_CAPABILITIES)
    assert list(ROLES) == ROLE_COLUMNS
    for capability, row in C6_MATRIX.items():
        for role, allowed in zip(ROLE_COLUMNS, row, strict=True):
            assert (capability in ROLE_CAPABILITIES[role]) is (allowed == "1"), (role, capability)


@pytest.mark.django_db
def test_union_des_roles(make_staff):
    user = make_staff("GESTIONNAIRE_CATALOGUE", "GESTIONNAIRE_COMMANDES")
    assert user_roles(user) == ["GESTIONNAIRE_CATALOGUE", "GESTIONNAIRE_COMMANDES"]
    assert (
        user_capabilities(user)
        == ROLE_CAPABILITIES["GESTIONNAIRE_CATALOGUE"] | ROLE_CAPABILITIES["GESTIONNAIRE_COMMANDES"]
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


@pytest.mark.django_db
def test_migration_des_anciens_roles(make_staff):
    """Responsable boutique, Marketing et Statistiques deviennent Administrateur général."""
    merge = importlib.import_module("apps.accounts.migrations.0002_merge_admin_roles").merge_roles
    marketing = make_staff("MARKETING")
    both = make_staff("STATS_AUDIT", "GESTIONNAIRE_COMMANDES", email="deux@exemple.ci")
    other = make_staff("GESTIONNAIRE_CATALOGUE", email="catalogue@exemple.ci")
    merge(django_apps, None)
    assert user_roles(marketing) == ["ADMIN_GENERAL"]
    assert user_roles(both) == ["ADMIN_GENERAL", "GESTIONNAIRE_COMMANDES"]
    assert user_roles(other) == ["GESTIONNAIRE_CATALOGUE"]
    assert not Group.objects.filter(name__in=["RESPONSABLE_BOUTIQUE", "MARKETING", "STATS_AUDIT"]).exists()
