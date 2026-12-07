from django.core.management.base import BaseCommand

from apps.notifications import services


class Command(BaseCommand):
    help = (
        "À planifier (Cron cPanel) toutes les 5 à 15 minutes : envoie le rappel de stock du créneau "
        "atteint (2 par jour, heures réglées dans l'admin) et renvoie les notifications en attente."
    )

    def handle(self, *args, **options):
        if not services.push_configured():
            self.stdout.write("Notifications non configurées (VAPID_PUBLIC_KEY / VAPID_PRIVATE_KEY).")
            return
        message = services.send_stock_reminder()
        if message:
            services.deliver(message)
        retried = services.retry_pending()
        self.stdout.write(f"Rappel envoyé : {'oui' if message else 'non'} ; messages relancés : {retried}.")
