"""Comptes clients : inscription, connexion, sessions, mot de passe oublié, profil, historique, RGPD.

Sécurité :
- jetons « scope customer » (apps.accounts.tokens) : refusés par l'administration ;
- un membre du personnel ne se connecte pas comme client (et son e-mail ne peut pas être réutilisé) ;
- mot de passe oublié : réponse identique que le compte existe ou non (pas d'énumération) ;
- changer ou réinitialiser le mot de passe ferme toutes les sessions.
"""

import logging
from collections import defaultdict

from django.conf import settings
from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.models import update_last_login
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.mail import send_mail
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.utils import timezone
from django.utils.encoding import force_bytes, force_str
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode
from rest_framework.exceptions import ValidationError
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.settings import api_settings as jwt_settings
from rest_framework_simplejwt.tokens import RefreshToken

from apps.accounts.services import (
    INVALID_CREDENTIALS_MESSAGE,
    SESSION_EXPIRED_MESSAGE,
    InvalidCredentials,
    SessionExpired,
    mask_email,
    revoke_all_sessions,
)
from apps.accounts.tokens import CUSTOMER_SCOPE, is_customer_token, issue_tokens, password_fingerprint_matches
from apps.core.exceptions import BusinessError, ConflictError
from apps.orders.choices import OrderStatus
from apps.orders.models import Order, OrderItem

from .models import MAX_ADDRESSES, NOTIFICATION_CHANNELS, CustomerAddress, CustomerProfile

logger = logging.getLogger(__name__)
User = get_user_model()

RESET_SENT_MESSAGE = "Si un compte correspond à cette adresse, un e-mail de réinitialisation a été envoyé."
RESET_DONE_MESSAGE = "Votre mot de passe a été modifié. Vous pouvez vous connecter."
EMAIL_TAKEN_MESSAGE = "Un compte existe déjà avec cette adresse e-mail."
IN_PROGRESS = (
    OrderStatus.PENDING,
    OrderStatus.PREPARING,
    OrderStatus.READY_FOR_PICKUP,
    OrderStatus.SHIPPED,
)


class InvalidResetToken(BusinessError):
    status_code, code = 400, "invalid_token"


class OrdersInProgress(ConflictError):
    code = "orders_in_progress"


def is_customer(user) -> bool:
    return bool(
        user and user.is_authenticated and user.is_active and not user.is_staff and _has_profile(user)
    )


def _has_profile(user) -> bool:
    try:
        return user.customer_profile is not None
    except CustomerProfile.DoesNotExist:
        return False


def customer_tokens(user) -> dict:
    return issue_tokens(user, scope=CUSTOMER_SCOPE)


def _check_password(password: str, user, field: str) -> None:
    try:
        validate_password(password, user=user)
    except DjangoValidationError as exc:
        raise ValidationError({field: list(exc.messages)}) from exc


# --- Inscription et connexion ---------------------------------------------------------------


@transaction.atomic
def register_customer(
    *,
    email,
    password,
    first_name,
    last_name,
    phone,
    civility="",
    marketing_consent=False,
    affiliation="external",
    student_number="",
    default_room_code="",
    addresses=(),
) -> tuple:
    """Crée le compte et son profil puis ouvre la session ; renvoie (user, jetons)."""
    email = email.strip().lower()
    if User.objects.filter(email__iexact=email).exists():
        raise ValidationError({"email": [EMAIL_TAKEN_MESSAGE]})
    user = User(email=email, first_name=first_name, last_name=last_name, phone=phone, is_staff=False)
    _check_password(password, user, "password")
    user.set_password(password)
    user.save()
    CustomerProfile.objects.create(
        user=user,
        civility=civility,
        marketing_consent=marketing_consent,
        marketing_consent_at=timezone.now() if marketing_consent else None,
        affiliation=affiliation,
        student_number=student_number,
        default_room_code=default_room_code,
    )
    for data in addresses:
        add_address(user=user, data=data)
    update_last_login(None, user)
    logger.info("Compte client créé : %s", mask_email(email))
    return user, customer_tokens(user)


def login_customer(*, email: str, password: str, request=None) -> tuple:
    user = authenticate(request, email=(email or "").strip(), password=password)
    if not is_customer(user):
        # Même message que le compte n'existe pas, soit inactif ou soit un compte du personnel.
        raise InvalidCredentials(INVALID_CREDENTIALS_MESSAGE)
    update_last_login(None, user)
    return user, customer_tokens(user)


def refresh_customer_session(*, refresh: str) -> dict:
    """Rotation : nouveau couple de jetons client, l'ancien refresh passe en liste noire."""
    try:
        token = RefreshToken(refresh)
    except TokenError as exc:
        raise SessionExpired(SESSION_EXPIRED_MESSAGE) from exc
    user = User.objects.filter(**{jwt_settings.USER_ID_FIELD: token.get(jwt_settings.USER_ID_CLAIM)}).first()
    if not (is_customer_token(token) and is_customer(user) and password_fingerprint_matches(token, user)):
        token.blacklist()
        raise SessionExpired(SESSION_EXPIRED_MESSAGE)
    _, newly_blacklisted = token.blacklist()
    if not newly_blacklisted:
        raise SessionExpired(SESSION_EXPIRED_MESSAGE)
    return customer_tokens(user)


# --- Mot de passe oublié ---------------------------------------------------------------------


def reset_link(user) -> str:
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = default_token_generator.make_token(user)
    return f"{settings.PUBLIC_WEB_BASE_URL}/mot-de-passe-oublie/nouveau?uid={uid}&token={token}"


def request_password_reset(*, email: str) -> None:
    """Envoie le lien si un compte client correspond ; ne dit jamais si c'est le cas."""
    user = User.objects.filter(email__iexact=(email or "").strip()).first()
    if not is_customer(user):
        logger.info("Réinitialisation demandée pour une adresse sans compte client : %s", mask_email(email))
        return
    send_mail(
        subject="Boutique INP-HB — réinitialisation de votre mot de passe",
        message=(
            f"Bonjour {user.first_name},\n\n"
            "Vous avez demandé à changer le mot de passe de votre compte Boutique INP-HB.\n"
            f"Ouvrez ce lien pour en choisir un nouveau (valable "
            f"{settings.PASSWORD_RESET_TIMEOUT // 3600} h) :\n\n{reset_link(user)}\n\n"
            "Si vous n'êtes pas à l'origine de cette demande, ignorez ce message : "
            "votre mot de passe reste inchangé.\n\nLa Boutique INP-HB"
        ),
        from_email=None,
        recipient_list=[user.email],
        fail_silently=False,
    )


@transaction.atomic
def confirm_password_reset(*, uid: str, token: str, new_password: str) -> None:
    try:
        pk = force_str(urlsafe_base64_decode(uid))
        user = User.objects.select_for_update().filter(pk=pk).first()
    except (ValueError, TypeError, OverflowError):
        user = None
    if not is_customer(user) or not default_token_generator.check_token(user, token):
        raise InvalidResetToken("Ce lien de réinitialisation est invalide ou a expiré.")
    _check_password(new_password, user, "new_password")
    user.set_password(new_password)  # invalide aussi le lien (le jeton dépend du mot de passe)
    user.save(update_fields=["password", "updated_at"])
    revoke_all_sessions(user)  # toutes les sessions ouvertes sont fermées


# --- Profil -------------------------------------------------------------------------------------


@transaction.atomic
def update_profile(*, user, data: dict):
    profile = user.customer_profile
    for name in ("first_name", "last_name", "phone"):
        if name in data:
            setattr(user, name, data[name])
    user.save(update_fields=["first_name", "last_name", "phone", "updated_at"])
    if "default_pickup_point" in data:
        profile.default_pickup_point = data["default_pickup_point"]
    for name in ("civility", "affiliation", "student_number", "default_room_code"):
        if name in data:
            setattr(profile, name, data[name])
    if "notification_preferences" in data:
        merged = {**profile.notification_preferences, **data["notification_preferences"]}
        profile.notification_preferences = {key: bool(merged.get(key)) for key in NOTIFICATION_CHANNELS}
    if "marketing_consent" in data and data["marketing_consent"] != profile.marketing_consent:
        profile.marketing_consent = data["marketing_consent"]
        profile.marketing_consent_at = timezone.now() if profile.marketing_consent else None
    profile.save()
    return user


# --- Adresses ---------------------------------------------------------------------------------------


class TooManyAddresses(BusinessError):
    code = "too_many_addresses"


def _make_default(address: CustomerAddress) -> None:
    CustomerAddress.objects.filter(user_id=address.user_id, is_default=True).exclude(pk=address.pk).update(
        is_default=False
    )


@transaction.atomic
def add_address(*, user, data: dict) -> CustomerAddress:
    """Ajoute une adresse ; la première devient l'adresse principale."""
    existing = CustomerAddress.objects.select_for_update().filter(user=user)
    count = existing.count()
    if count >= MAX_ADDRESSES:
        raise TooManyAddresses(f"{MAX_ADDRESSES} adresses au maximum : supprimez-en une avant d'en ajouter.")
    data = dict(data)
    is_default = data.pop("is_default", False) or count == 0
    if is_default:
        existing.filter(is_default=True).update(is_default=False)
    return CustomerAddress.objects.create(user=user, is_default=is_default, **data)


@transaction.atomic
def update_address(*, address: CustomerAddress, data: dict) -> CustomerAddress:
    data = dict(data)
    make_default = data.pop("is_default", None)
    for name, value in data.items():
        setattr(address, name, value)
    if make_default:
        _make_default(address)
        address.is_default = True
    address.save()
    return address


@transaction.atomic
def delete_address(*, address: CustomerAddress) -> None:
    """Supprime une adresse ; si c'était la principale, la plus ancienne restante prend le relais."""
    was_default, user_id = address.is_default, address.user_id
    address.delete()
    if was_default:
        nxt = CustomerAddress.objects.filter(user_id=user_id).order_by("created_at").first()
        if nxt is not None:
            nxt.is_default = True
            nxt.save(update_fields=["is_default", "updated_at"])


def change_customer_password(*, user, current_password: str, new_password: str) -> dict:
    if not user.check_password(current_password):
        raise ValidationError({"current_password": ["Mot de passe actuel incorrect."]})
    _check_password(new_password, user, "new_password")
    user.set_password(new_password)
    user.save(update_fields=["password", "updated_at"])
    revoke_all_sessions(user)
    return customer_tokens(user)


# --- Historique ---------------------------------------------------------------------------------


def customer_orders(user):
    return Order.objects.filter(customer=user)


def _months(count: int = 12) -> list[str]:
    today = timezone.localdate()
    months = []
    year, month = today.year, today.month
    for _ in range(count):
        months.append(f"{year:04d}-{month:02d}")
        month -= 1
        if month == 0:
            year, month = year - 1, 12
    return list(reversed(months))


def purchase_history(user) -> dict:
    """Historique de consommation (même forme côté client et côté personnel)."""
    orders = customer_orders(user)
    live = orders.exclude(status=OrderStatus.CANCELLED)
    totals = live.aggregate(
        count=Count("id"),
        total=Sum("total_xof"),
        savings=Sum("discount_xof"),
        collected=Count("id", filter=Q(status=OrderStatus.COLLECTED)),
        collected_total=Sum("total_xof", filter=Q(status=OrderStatus.COLLECTED)),
    )
    dates = list(live.order_by("created_at").values_list("created_at", flat=True))

    monthly = dict.fromkeys(_months(), None)
    for order in live.only("created_at", "total_xof"):
        key = timezone.localtime(order.created_at).strftime("%Y-%m")
        if key in monthly:
            current = monthly[key] or {"orders": 0, "total_xof": 0}
            monthly[key] = {
                "orders": current["orders"] + 1,
                "total_xof": current["total_xof"] + order.total_xof,
            }

    items = (
        OrderItem.objects.filter(order__in=live)
        .select_related("order", "product__category", "variant")
        .prefetch_related("product__images")
    )
    categories: dict[str, dict] = defaultdict(lambda: {"quantity": 0, "total_xof": 0})
    products: dict[int, dict] = {}
    for item in items:
        category = item.product.category.name if item.product.category_id else "Autre"
        categories[category]["quantity"] += item.quantity
        categories[category]["total_xof"] += item.line_total_xof
        row = products.setdefault(
            item.variant_id,
            {
                "product": item.product,
                "variant_label": item.variant_label,
                "product_name": item.product_name,
                "quantity": 0,
                "total_xof": 0,
                "orders": set(),
                "last": item.order.created_at,
            },
        )
        row["quantity"] += item.quantity
        row["total_xof"] += item.line_total_xof
        row["orders"].add(item.order_id)
        row["last"] = max(row["last"], item.order.created_at)

    count, total = totals["count"], totals["total"] or 0
    return {
        "orders_count": count,
        "collected_orders_count": totals["collected"],
        "cancelled_orders_count": orders.filter(status=OrderStatus.CANCELLED).count(),
        "total_ordered_xof": total,
        "total_collected_xof": totals["collected_total"] or 0,
        "savings_xof": totals["savings"] or 0,
        "average_order_xof": round(total / count) if count else None,
        "first_order_at": dates[0] if dates else None,
        "last_order_at": dates[-1] if dates else None,
        "monthly": [
            {"month": key, **(value or {"orders": 0, "total_xof": 0})} for key, value in monthly.items()
        ],
        "categories": sorted(
            ({"name": name, **value} for name, value in categories.items()),
            key=lambda row: -row["total_xof"],
        ),
        "products": [
            {
                "product_id": row["product"].pk,
                "product_slug": row["product"].slug,
                "product_name": row["product_name"],
                "variant_id": variant_id,
                "variant_label": row["variant_label"],
                "image": _main_image(row["product"]),
                "quantity": row["quantity"],
                "total_xof": row["total_xof"],
                "orders_count": len(row["orders"]),
                "last_purchased_at": row["last"],
                "still_available": row["product"].is_active and not row["product"].is_coming_soon,
            }
            for variant_id, row in sorted(products.items(), key=lambda pair: pair[1]["last"], reverse=True)
        ],
        # Fidélité et codes promo : modules de Phase 2 non encore livrés (aucune récompense inventée).
        "loyalty": {"collected_orders": totals["collected"], "next_reward": None},
        "promo_codes_used": [],
    }


def _main_image(product):
    images = list(product.images.all())
    return next((image for image in images if image.is_main), images[0] if images else None)


# --- Données personnelles -------------------------------------------------------------------------

ANONYMOUS = {"customer_first_name": "Client", "customer_last_name": "supprimé", "customer_email": ""}


@transaction.atomic
def delete_account(*, user, password: str) -> None:
    """Suppression du compte (droit à l'effacement).

    Refusée tant qu'une commande est en cours (la Boutique doit pouvoir joindre le client et lui
    remettre ses articles). Les commandes terminées restent dans la gestion de la Boutique (pièces
    commerciales), détachées du compte et anonymisées.
    """
    if not user.check_password(password):
        raise ValidationError({"password": ["Mot de passe incorrect."]})
    if customer_orders(user).filter(status__in=IN_PROGRESS).exists():
        raise OrdersInProgress(
            "Vous avez une commande en cours : la suppression sera possible une fois la commande "
            "retirée ou annulée."
        )
    customer_orders(user).update(customer=None, customer_phone="+2250000000000", **ANONYMOUS)
    revoke_all_sessions(user)
    logger.info("Compte client supprimé : %s", mask_email(user.email))
    user.delete()
