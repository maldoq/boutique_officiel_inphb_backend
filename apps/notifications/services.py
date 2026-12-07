"""Envoi des notifications Web Push et règles des alertes de stock.

Destinataires des alertes de stock : personnel actif ayant la capacité stock.manage (ou
super-utilisateur) et au moins un appareil abonné.

Envoi : à l'événement, le message est enregistré puis envoyé dans un fil séparé (la requête du
client n'attend pas les serveurs de notification). notifications_tick (Cron, toutes les 5 à 15 min)
renvoie ce qui n'est pas parti et déclenche les deux rappels quotidiens aux heures réglées.
"""

import datetime
import json
import logging
import threading

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import close_old_connections, transaction
from django.db.models import Q
from django.utils import timezone

from apps.accounts.capabilities import ROLE_CAPABILITIES, STOCK_MANAGE
from apps.core.models import SiteSettings

from .models import PushMessage, PushSubscription, ReminderRun

logger = logging.getLogger(__name__)
User = get_user_model()

STOCK_URL = "/admin/products?onglet=alertes"
MAX_ATTEMPTS = 5
GONE_STATUSES = {404, 410}  # abonnement expiré ou retiré par le navigateur
MAX_FAILURES = 5


def push_configured() -> bool:
    return bool(settings.VAPID_PUBLIC_KEY and settings.VAPID_PRIVATE_KEY)


def stock_recipients():
    roles = [code for code, caps in ROLE_CAPABILITIES.items() if STOCK_MANAGE in caps]
    return (
        User.objects.filter(is_active=True, is_staff=True)
        .filter(Q(is_superuser=True) | Q(groups__name__in=roles))
        .distinct()
    )


# --- Envoi ----------------------------------------------------------------------------------


def _send_one(subscription: PushSubscription, payload: str) -> bool:
    from pywebpush import WebPushException, webpush

    try:
        webpush(
            subscription_info=subscription.as_subscription_info(),
            data=payload,
            vapid_private_key=settings.VAPID_PRIVATE_KEY,
            vapid_claims={"sub": settings.VAPID_SUBJECT},
            ttl=12 * 3600,
            timeout=10,
        )
    except WebPushException as exc:
        status = getattr(exc.response, "status_code", None)
        subscription.failure_count += 1
        if status in GONE_STATUSES or subscription.failure_count >= MAX_FAILURES:
            subscription.is_active = False
        subscription.save(update_fields=["failure_count", "is_active", "updated_at"])
        logger.info("Envoi push refusé (%s) pour %s", status, subscription.pk)
        return False
    except Exception:  # réseau indisponible, etc. : on réessaiera au prochain passage
        logger.exception("Envoi push impossible pour %s", subscription.pk)
        return False
    subscription.failure_count = 0
    subscription.last_success_at = timezone.now()
    subscription.save(update_fields=["failure_count", "last_success_at", "updated_at"])
    return True


def deliver(message: PushMessage) -> int:
    """Envoie le message à tous les appareils actifs de ses destinataires ; renvoie le nombre atteint."""
    if message.sent_at or not push_configured():
        return message.delivered
    subscriptions = PushSubscription.objects.filter(
        is_active=True, user__in=message.recipients.all(), user__is_active=True
    )
    payload = json.dumps(message.payload(), ensure_ascii=False)
    delivered = sum(_send_one(sub, payload) for sub in subscriptions)
    message.attempts += 1
    message.delivered = delivered
    # Parti si au moins un appareil l'a reçu, s'il n'y a aucun appareil, ou après trop d'essais.
    if delivered or not subscriptions or message.attempts >= MAX_ATTEMPTS:
        message.sent_at = timezone.now()
    message.save(update_fields=["attempts", "delivered", "sent_at", "updated_at"])
    return delivered


def _deliver_in_background(message_id: int) -> None:
    def run():
        close_old_connections()
        try:
            message = PushMessage.objects.filter(pk=message_id, sent_at__isnull=True).first()
            if message:
                deliver(message)
        finally:
            close_old_connections()

    if settings.NOTIFICATIONS_SEND_INLINE:
        run()
    else:
        threading.Thread(target=run, name=f"push-{message_id}", daemon=True).start()


def queue(
    *, kind: str, title: str, body: str, users, url: str = "/admin", tag: str = ""
) -> PushMessage | None:
    """Enregistre un message pour ces destinataires et l'envoie dès la fin de la transaction."""
    users = list(users)
    if not users:
        return None
    message = PushMessage.objects.create(kind=kind, title=title, body=body[:400], url=url, tag=tag)
    message.recipients.set(users)
    transaction.on_commit(lambda: _deliver_in_background(message.pk))
    return message


def retry_pending() -> int:
    """Renvoie les messages restés en attente (envoi immédiat échoué ou serveur redémarré)."""
    cutoff = timezone.now() - datetime.timedelta(minutes=1)
    pending = list(PushMessage.objects.filter(sent_at__isnull=True, created_at__lte=cutoff))
    for message in pending:
        deliver(message)
    return len(pending)


# --- Alertes de stock ---------------------------------------------------------------------------


def on_stock_level_crossed(*, variant, after: int, level: str, **_):
    site = SiteSettings.load()
    if not site.stock_push_enabled:
        return None
    name = f"{variant.product.name} – {variant.label}" if variant.label else variant.product.name
    if level == "out":
        title, body = "Rupture de stock", f"{name} n'est plus disponible."
    else:
        title = "Stock bas"
        body = f"{name} : plus que {after} en stock."
    return queue(
        kind=PushMessage.Kind.STOCK_ALERT,
        title=title,
        body=body,
        users=stock_recipients(),
        url=STOCK_URL,
        tag=f"stock-{variant.pk}",
    )


def stock_summary() -> tuple[int, int, list[str]]:
    from apps.inventory.selectors import low_stock_variants, out_of_stock_variants

    out = list(out_of_stock_variants().filter(product__is_coming_soon=False)[:50])
    low = list(low_stock_variants().filter(product__is_coming_soon=False)[:50])
    names = [v.product.name + (f" – {v.label}" if v.label else "") for v in (out + low)[:3]]
    return len(out), len(low), names


def due_slot(now=None) -> int | None:
    """Créneau de rappel à envoyer maintenant (le plus récent passé et pas encore envoyé aujourd'hui)."""
    site = SiteSettings.load()
    if not site.stock_push_enabled:
        return None
    now = timezone.localtime(now)
    done = set(ReminderRun.objects.filter(day=now.date()).values_list("slot", flat=True))
    slots = sorted(
        ((site.stock_reminder_first, 1), (site.stock_reminder_second, 2)), key=lambda item: item[0]
    )
    passed = [slot for at, slot in slots if now.time() >= at]
    if not passed or passed[-1] in done:
        return None
    return passed[-1]


@transaction.atomic
def send_stock_reminder(now=None) -> PushMessage | None:
    slot = due_slot(now)
    if slot is None:
        return None
    day = timezone.localtime(now).date()
    run, created = ReminderRun.objects.get_or_create(day=day, slot=slot)
    if not created:
        return None
    # Un créneau plus ancien non envoyé (serveur arrêté…) est considéré comme passé.
    if slot == 2:
        ReminderRun.objects.get_or_create(day=day, slot=1)
    out, low, names = stock_summary()
    if not (out or low):
        return None
    parts = []
    if out:
        parts.append(f"{out} en rupture")
    if low:
        parts.append(f"{low} en stock bas")
    body = ", ".join(parts) + (f" — {', '.join(names)}" if names else "") + "."
    message = queue(
        kind=PushMessage.Kind.STOCK_REMINDER,
        title="Rappel : stock à réapprovisionner",
        body=body,
        users=stock_recipients(),
        url=STOCK_URL,
        tag="stock-reminder",
    )
    run.message = message
    run.save(update_fields=["message"])
    return message
