from django.apps import AppConfig


class CustomersConfig(AppConfig):
    """Comptes clients (Phase 2, décision D04) : l'achat invité reste possible, le compte est facultatif."""

    name = "apps.customers"
    label = "customers"
    verbose_name = "Comptes clients"
