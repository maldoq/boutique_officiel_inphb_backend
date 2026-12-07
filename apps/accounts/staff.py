"""Comptes du personnel (administrateurs et agents) gérés depuis l'admin Angular (capacité users.manage).

Les livreurs ont leur propre écran (Livraisons › Livreurs) : ils sont exclus d'ici et le rôle LIVREUR
ne peut pas être attribué depuis cet écran.

Garde-fous :
- un compte super-utilisateur ne se modifie que par un super-utilisateur ;
- on ne peut ni se désactiver soi-même ni se retirer la gestion du personnel ;
- il reste toujours au moins un compte actif capable de gérer le personnel.
"""

import secrets

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from rest_framework.exceptions import ValidationError

from apps.core.exceptions import BusinessError
from apps.core.signals import emit_sensitive_change

from .capabilities import (
    ADMIN_GENERAL,
    LIVREUR,
    ROLE_CAPABILITIES,
    ROLES,
    USERS_MANAGE,
    user_roles,
)
from .services import revoke_all_sessions

User = get_user_model()

STAFF_ROLES = tuple(code for code in ROLES if code != LIVREUR)
MANAGER_ROLES = tuple(code for code in STAFF_ROLES if USERS_MANAGE in ROLE_CAPABILITIES[code])


class StaffForbidden(BusinessError):
    status_code, code = 403, "staff_forbidden"


class LastManager(BusinessError):
    status_code, code = 409, "last_staff_manager"


def generate_temporary_password() -> str:
    return f"Adm-{secrets.token_urlsafe(9)}"


def staff_queryset():
    """Personnel hors livreurs (comptes is_staff sans profil livreur ni rôle Livreur seul)."""
    memberships = User.groups.through.objects.filter(user_id=OuterRef("pk"))
    return (
        User.objects.filter(is_staff=True, courier__isnull=True)
        .filter(
            Q(is_superuser=True)
            | Exists(memberships.filter(group__name__in=STAFF_ROLES))
            | ~Exists(memberships.filter(group__name=LIVREUR))
        )
        .order_by("-is_active", "last_name", "first_name", "email")
    )


def _active_managers():
    return User.objects.filter(is_active=True, is_staff=True).filter(
        Q(is_superuser=True) | Q(groups__name__in=MANAGER_ROLES)
    )


def _is_manager(user, roles=None, is_active=None) -> bool:
    active = user.is_active if is_active is None else is_active
    roles = user_roles(user) if roles is None else roles
    return active and (user.is_superuser or any(code in MANAGER_ROLES for code in roles))


def _check_roles(roles) -> list[str]:
    roles = list(dict.fromkeys(roles or []))
    unknown = [code for code in roles if code not in STAFF_ROLES]
    if unknown:
        raise ValidationError({"roles": [f"Rôle non attribuable ici : {', '.join(unknown)}."]})
    if not roles:
        raise ValidationError({"roles": ["Choisissez au moins un rôle."]})
    return roles


def _check_editable(target, actor):
    if target.is_superuser and not actor.is_superuser:
        raise StaffForbidden("Seul un super-utilisateur peut modifier ce compte.")


@transaction.atomic
def create_staff(*, data: dict, actor, request=None) -> tuple:
    email = data["email"].strip().lower()
    if User.objects.filter(email__iexact=email).exists():
        raise ValidationError({"email": ["Un compte existe déjà avec cette adresse e-mail."]})
    roles = _check_roles(data.get("roles"))
    if ADMIN_GENERAL in roles and not (actor.is_superuser or ADMIN_GENERAL in user_roles(actor)):
        raise StaffForbidden("Seul un administrateur général peut nommer un administrateur général.")
    password = generate_temporary_password()
    account = User(
        email=email,
        first_name=data["first_name"],
        last_name=data["last_name"],
        phone=data.get("phone", ""),
        is_staff=True,
        must_change_password=True,
    )
    account.set_password(password)
    account.save()
    account.groups.set(Group.objects.filter(name__in=roles))
    for code in roles:  # groupes absents si setup_roles n'a pas été lancé
        account.groups.add(Group.objects.get_or_create(name=code)[0])
    emit_sensitive_change(
        sender=User,
        actor=actor,
        action="staff.create",
        obj=account,
        changes={"email": [None, email], "roles": [None, roles]},
        request=request,
    )
    return account, password


@transaction.atomic
def update_staff(*, target, data: dict, actor, request=None):
    target = User.objects.select_for_update().get(pk=target.pk)
    _check_editable(target, actor)
    before_roles = user_roles(target)
    roles = _check_roles(data["roles"]) if "roles" in data else before_roles
    is_active = data.get("is_active", target.is_active)

    if target.pk == actor.pk:
        if not is_active:
            raise StaffForbidden("Vous ne pouvez pas désactiver votre propre compte.")
        if not _is_manager(target, roles, is_active):
            raise StaffForbidden("Vous ne pouvez pas vous retirer la gestion du personnel.")
    if ADMIN_GENERAL in set(roles) ^ set(before_roles) and not (
        actor.is_superuser or ADMIN_GENERAL in user_roles(actor)
    ):
        raise StaffForbidden(
            "Seul un administrateur général peut nommer ou retirer un administrateur général."
        )
    if _is_manager(target) and not _is_manager(target, roles, is_active):
        if not _active_managers().exclude(pk=target.pk).exists():
            raise LastManager("Il doit rester au moins un compte actif capable de gérer le personnel.")

    changes = {}
    for field in ("first_name", "last_name", "phone"):
        if field in data and data[field] != getattr(target, field):
            changes[field] = [getattr(target, field), data[field]]
            setattr(target, field, data[field])
    if is_active != target.is_active:
        changes["is_active"] = [target.is_active, is_active]
        target.is_active = is_active
    target.save()
    if roles != before_roles:
        changes["roles"] = [before_roles, roles]
        target.groups.remove(*target.groups.filter(name__in=STAFF_ROLES))
        for code in roles:
            target.groups.add(Group.objects.get_or_create(name=code)[0])
    if changes.get("is_active") == [True, False] or "roles" in changes:
        # Droits retirés ou compte fermé : les sessions ouvertes se terminent.
        changes["revoked_sessions"] = [None, revoke_all_sessions(target)]
    if changes:
        emit_sensitive_change(
            sender=User, actor=actor, action="staff.update", obj=target, changes=changes, request=request
        )
    return target


@transaction.atomic
def reset_staff_password(*, target, actor, request=None) -> str:
    _check_editable(target, actor)
    if target.pk == actor.pk:
        raise StaffForbidden("Changez votre propre mot de passe depuis « Mot de passe ».")
    password = generate_temporary_password()
    target.set_password(password)
    target.must_change_password = True
    target.save(update_fields=["password", "must_change_password", "updated_at"])
    revoked = revoke_all_sessions(target)
    emit_sensitive_change(
        sender=User,
        actor=actor,
        action="staff.password_reset",
        obj=target,
        changes={"revoked_sessions": [None, revoked]},
        request=request,
    )
    return password
