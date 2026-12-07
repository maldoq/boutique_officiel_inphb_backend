from rest_framework_simplejwt.authentication import JWTAuthentication as BaseJWTAuthentication
from rest_framework_simplejwt.exceptions import AuthenticationFailed

from .tokens import is_customer_token, password_fingerprint_matches

SESSION_EXPIRED = "Votre session a expiré. Veuillez vous reconnecter."


class JWTAuthentication(BaseJWTAuthentication):
    """JWT Bearer du personnel + rejet des jetons émis avant le dernier changement de mot de passe.

    Un jeton client (scope « customer ») n'est jamais accepté ici (administration).
    """

    def get_user(self, validated_token):
        if is_customer_token(validated_token):
            raise AuthenticationFailed(SESSION_EXPIRED, code="authentication_failed")
        user = super().get_user(validated_token)  # refuse aussi les comptes inactifs ou supprimés
        if not password_fingerprint_matches(validated_token, user):
            raise AuthenticationFailed(SESSION_EXPIRED, code="authentication_failed")
        return user


class CustomerJWTAuthentication(BaseJWTAuthentication):
    """JWT Bearer des clients (espace /me/) : seuls les jetons scope « customer » d'un compte client."""

    def get_user(self, validated_token):
        if not is_customer_token(validated_token):
            raise AuthenticationFailed(SESSION_EXPIRED, code="authentication_failed")
        user = super().get_user(validated_token)
        if user.is_staff or not password_fingerprint_matches(validated_token, user):
            raise AuthenticationFailed(SESSION_EXPIRED, code="authentication_failed")
        return user


class OptionalCustomerJWTAuthentication(CustomerJWTAuthentication):
    """Commande et panier : rattache la commande au client connecté, sans jamais la bloquer.

    Jeton absent, expiré ou invalide ⇒ requête traitée comme celle d'un invité (une commande ne doit
    pas échouer parce qu'une session a expiré pendant le passage en caisse).
    """

    def authenticate(self, request):
        try:
            return super().authenticate(request)
        except AuthenticationFailed:  # InvalidToken (jeton expiré ou mal formé) en hérite
            return None

    def authenticate_header(self, request):
        return None  # jamais de 401 sur ces routes publiques
