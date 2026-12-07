from django.apps import AppConfig


class OrdersConfig(AppConfig):
    name = "apps.orders"
    label = "orders"
    verbose_name = "Commandes"

    def ready(self):
        from apps.core.app_config import register_app_config_section

        from . import checks  # noqa: F401  (politique de stock prise en charge)
        from .selectors import payment_methods_for_app_config, pickup_points_for_app_config

        register_app_config_section("pickup_points", pickup_points_for_app_config)
        register_app_config_section("payment_methods", payment_methods_for_app_config)

        from .delivery import zones_for_app_config

        register_app_config_section("delivery_zones", zones_for_app_config)
