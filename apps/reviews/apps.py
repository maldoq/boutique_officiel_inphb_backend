from django.apps import AppConfig


class ReviewsConfig(AppConfig):
    """Avis clients sur les produits : note de 1 à 5 et commentaire, modérés par la Boutique."""

    name = "apps.reviews"
    label = "reviews"
    verbose_name = "Avis clients"
