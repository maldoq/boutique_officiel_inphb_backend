from django.apps import AppConfig


class NotificationsConfig(AppConfig):
    name = "apps.notifications"
    label = "notifications"
    verbose_name = "Notifications"

    def ready(self):
        from apps.inventory.signals import stock_level_crossed

        from .services import on_stock_level_crossed

        stock_level_crossed.connect(
            lambda sender, **kwargs: on_stock_level_crossed(**kwargs),
            weak=False,
            dispatch_uid="notifications.stock_level_crossed",
        )
