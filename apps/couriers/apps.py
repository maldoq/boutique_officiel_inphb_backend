from django.apps import AppConfig


class CouriersConfig(AppConfig):
    name = "apps.couriers"
    label = "couriers"
    verbose_name = "Livreurs"

    def ready(self):
        from apps.orders.signals import order_status_changed

        from .signals import sync_assignments

        order_status_changed.connect(sync_assignments, dispatch_uid="couriers.sync_assignments")
