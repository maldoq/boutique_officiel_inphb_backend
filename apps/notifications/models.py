"""Notifications sur les appareils du personnel (Web Push).

PushSubscription : un navigateur (ordinateur, téléphone) abonné par un membre du personnel.
PushMessage : file d'envoi ; un message est envoyé tout de suite après l'événement, et la tâche
planifiée (notifications_tick) renvoie ceux qui n'ont pas pu partir.
ReminderRun : trace des rappels quotidiens déjà envoyés (un seul par créneau et par jour).
"""

from django.conf import settings
from django.db import models

from apps.core.models import TimeStampedModel


class PushSubscription(TimeStampedModel):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="membre du personnel",
        on_delete=models.CASCADE,
        related_name="push_subscriptions",
    )
    endpoint = models.CharField("adresse d'envoi", max_length=1000, unique=True)
    p256dh = models.CharField("clé publique du navigateur", max_length=200)
    auth = models.CharField("secret d'authentification", max_length=100)
    user_agent = models.CharField("navigateur", max_length=255, blank=True)
    is_active = models.BooleanField("active", default=True)
    last_success_at = models.DateTimeField("dernier envoi réussi", null=True, blank=True)
    failure_count = models.PositiveSmallIntegerField("échecs consécutifs", default=0)

    class Meta:
        verbose_name = "appareil abonné"
        verbose_name_plural = "appareils abonnés"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.user} — {self.device_label}"

    @property
    def device_label(self) -> str:
        ua = self.user_agent.lower()
        browser = next(
            (
                name
                for key, name in (
                    ("edg/", "Edge"),
                    ("chrome", "Chrome"),
                    ("firefox", "Firefox"),
                    ("safari", "Safari"),
                )
                if key in ua
            ),
            "Navigateur",
        )
        system = next(
            (
                name
                for key, name in (
                    ("windows", "Windows"),
                    ("android", "Android"),
                    ("iphone", "iPhone"),
                    ("mac os", "Mac"),
                    ("linux", "Linux"),
                )
                if key in ua
            ),
            "",
        )
        return f"{browser} sur {system}" if system else browser

    def as_subscription_info(self) -> dict:
        return {"endpoint": self.endpoint, "keys": {"p256dh": self.p256dh, "auth": self.auth}}


class PushMessage(TimeStampedModel):
    class Kind(models.TextChoices):
        STOCK_ALERT = "stock_alert", "Alerte de stock"
        STOCK_REMINDER = "stock_reminder", "Rappel de stock"
        TEST = "test", "Test"

    kind = models.CharField("type", max_length=30, choices=Kind.choices)
    title = models.CharField("titre", max_length=120)
    body = models.CharField("texte", max_length=400)
    url = models.CharField("page ouverte au clic", max_length=255, default="/admin")
    tag = models.CharField(
        "regroupement",
        max_length=60,
        blank=True,
        help_text="Remplace la notification précédente du même tag.",
    )
    recipients = models.ManyToManyField(settings.AUTH_USER_MODEL, related_name="+", blank=True)
    sent_at = models.DateTimeField("envoyé le", null=True, blank=True)
    attempts = models.PositiveSmallIntegerField("tentatives", default=0)
    delivered = models.PositiveSmallIntegerField("appareils atteints", default=0)

    class Meta:
        verbose_name = "notification"
        verbose_name_plural = "notifications"
        ordering = ["-created_at"]

    def __str__(self):
        return self.title

    def payload(self) -> dict:
        return {"title": self.title, "body": self.body, "url": self.url, "tag": self.tag or self.kind}


class ReminderRun(models.Model):
    day = models.DateField("jour")
    slot = models.PositiveSmallIntegerField("créneau")  # 1 ou 2
    ran_at = models.DateTimeField("exécuté le", auto_now_add=True)
    message = models.ForeignKey(PushMessage, null=True, blank=True, on_delete=models.SET_NULL)

    class Meta:
        verbose_name = "rappel de stock envoyé"
        verbose_name_plural = "rappels de stock envoyés"
        constraints = [models.UniqueConstraint(fields=["day", "slot"], name="notifications_one_run_per_slot")]

    def __str__(self):
        return f"Rappel {self.slot} du {self.day:%d/%m/%Y}"
