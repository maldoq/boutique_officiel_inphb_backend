"""Émission des jetons JWT (personnel et clients).

Chaque jeton porte une empreinte du mot de passe (claim « pwd ») : changer ou réinitialiser le
mot de passe invalide immédiatement toutes les sessions existantes, jetons d'accès compris.

Les jetons des clients portent en plus « scope = customer » : ils ne sont acceptés que par l'espace
client (/me/…), jamais par l'administration, et un jeton du personnel n'ouvre pas l'espace client.
"""

from django.conf import settings
from django.utils.crypto import constant_time_compare, salted_hmac
from rest_framework_simplejwt.tokens import RefreshToken

PASSWORD_CLAIM = "pwd"
SCOPE_CLAIM = "scope"
CUSTOMER_SCOPE = "customer"


def password_fingerprint(user) -> str:
    """Empreinte courte et non réversible du hachage de mot de passe courant."""
    return salted_hmac("accounts.tokens.password", user.password).hexdigest()[:16]


def password_fingerprint_matches(token, user) -> bool:
    return constant_time_compare(str(token.get(PASSWORD_CLAIM, "")), password_fingerprint(user))


def access_lifetime_seconds() -> int:
    return int(settings.SIMPLE_JWT["ACCESS_TOKEN_LIFETIME"].total_seconds())


def is_customer_token(token) -> bool:
    return token.get(SCOPE_CLAIM) == CUSTOMER_SCOPE


def issue_tokens(user, *, scope: str | None = None) -> dict:
    """Nouvelle paire access/refresh (le refresh est enregistré pour pouvoir être révoqué)."""
    refresh = RefreshToken.for_user(user)
    refresh[PASSWORD_CLAIM] = password_fingerprint(user)  # recopié dans le jeton d'accès
    if scope:
        refresh[SCOPE_CLAIM] = scope  # recopié aussi dans le jeton d'accès
    return {
        "access": str(refresh.access_token),
        "refresh": str(refresh),
        "access_expires_in": access_lifetime_seconds(),
    }
