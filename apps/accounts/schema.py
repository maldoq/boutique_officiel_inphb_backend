"""Documentation OpenAPI de l'authentification JWT du projet (bouton « Authorize » de Swagger)."""

from drf_spectacular.contrib.rest_framework_simplejwt import SimpleJWTScheme


class StaffJWTScheme(SimpleJWTScheme):
    target_class = "apps.accounts.authentication.JWTAuthentication"
    name = "jwtAuth"


class CustomerJWTScheme(SimpleJWTScheme):
    """Jeton d'un compte client (espace /me/), distinct du jeton du personnel."""

    target_class = "apps.accounts.authentication.CustomerJWTAuthentication"
    name = "customerJwtAuth"


class OptionalCustomerJWTScheme(SimpleJWTScheme):
    """Jeton client facultatif (commande rattachée au compte si présent)."""

    target_class = "apps.accounts.authentication.OptionalCustomerJWTAuthentication"
    name = "customerJwtAuthOptional"
    optional = True
