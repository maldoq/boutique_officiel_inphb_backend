"""Profil client : préférences et consentements d'un compte client (l'identité vit dans accounts.User).

Un compte client = un User NON staff avec un CustomerProfile. Le personnel n'a pas de profil client :
ses identifiants n'ouvrent pas l'espace client, et inversement.
"""

from django.conf import settings
from django.core.validators import MaxLengthValidator
from django.db import models
from django.db.models import Q

from apps.core.models import TimeStampedModel
from apps.core.phone import validate_phone
from apps.orders.choices import CustomerAffiliation
from apps.orders.models import (
    ROOM_CODE_VALIDATOR,
    CampusPlace,
    DeliveryZone,
    PickupPoint,
    normalize_room_code,
)


def default_notification_preferences() -> dict:
    # SMS et WhatsApp : désactivés tant que ces canaux ne sont pas contractualisés (cahier §8).
    return {"email": True, "sms": False, "whatsapp": False}


NOTIFICATION_CHANNELS = ("email", "sms", "whatsapp")


class Civility(models.TextChoices):
    MADAME = "mme", "Madame"
    MONSIEUR = "m", "Monsieur"


class CustomerProfile(TimeStampedModel):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        verbose_name="compte",
        on_delete=models.CASCADE,
        related_name="customer_profile",
    )
    default_pickup_point = models.ForeignKey(
        PickupPoint,
        verbose_name="point de retrait préféré",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    civility = models.CharField("civilité", max_length=4, choices=Civility.choices, blank=True)
    # Lien avec l'INP-HB : étudiant(e) et personnel ont accès à la livraison sur le campus.
    affiliation = models.CharField(
        "profil", max_length=20, choices=CustomerAffiliation.choices, default=CustomerAffiliation.EXTERNAL
    )
    student_number = models.CharField(
        "matricule / n° agent", max_length=30, blank=True, help_text="Facultatif, aide le livreur."
    )
    default_room_code = models.CharField(
        "chambre habituelle", max_length=12, blank=True, validators=[ROOM_CODE_VALIDATOR], help_text="Ex. G72"
    )
    # Communications commerciales : consentement explicite et daté (cahier §13).
    marketing_consent = models.BooleanField("accepte les offres commerciales", default=False)
    marketing_consent_at = models.DateTimeField("consentement donné le", null=True, blank=True)
    notification_preferences = models.JSONField(
        "préférences de notification", default=default_notification_preferences
    )

    class Meta:
        verbose_name = "profil client"
        verbose_name_plural = "profils clients"

    def __str__(self):
        return self.user.email

    def save(self, *args, **kwargs):
        self.default_room_code = normalize_room_code(self.default_room_code)
        self.student_number = (self.student_number or "").strip().upper()
        super().save(*args, **kwargs)


class AddressKind(models.TextChoices):
    CAMPUS = "campus", "Sur le campus INP-HB"
    CITY = "city", "En ville"


MAX_ADDRESSES = 10


class CustomerAddress(TimeStampedModel):
    """Adresse enregistrée par le client (plusieurs possibles), proposée à la commande.

    Campus : chambre ou lieu de remise. Ville : ville, quartier et point de repère (en Côte d'Ivoire,
    le repère guide mieux le livreur que le nom de la rue). La commande copie l'adresse choisie.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name="compte", on_delete=models.CASCADE, related_name="addresses"
    )
    label = models.CharField("nom de l'adresse", max_length=40, help_text="Ex. Ma chambre, Maison, Bureau")
    kind = models.CharField("type", max_length=10, choices=AddressKind.choices, default=AddressKind.CITY)
    zone = models.ForeignKey(
        DeliveryZone,
        verbose_name="zone de livraison",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    recipient_name = models.CharField("destinataire", max_length=160, blank=True)
    recipient_phone = models.CharField(
        "téléphone du destinataire", max_length=20, blank=True, validators=[validate_phone]
    )
    room_code = models.CharField("chambre", max_length=12, blank=True, validators=[ROOM_CODE_VALIDATOR])
    campus_place = models.ForeignKey(
        CampusPlace,
        verbose_name="lieu de remise",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    city = models.CharField("ville", max_length=80, blank=True)
    district = models.CharField("commune / quartier", max_length=120, blank=True)
    address_line = models.CharField("rue, immeuble, porte", max_length=255, blank=True)
    landmark = models.CharField("point de repère", max_length=255, blank=True)
    instructions = models.TextField(
        "instructions au livreur", blank=True, validators=[MaxLengthValidator(300)]
    )
    is_default = models.BooleanField("adresse principale", default=False)

    class Meta:
        verbose_name = "adresse client"
        verbose_name_plural = "adresses clients"
        ordering = ["-is_default", "created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["user"], condition=Q(is_default=True), name="customers_one_default_address"
            ),
        ]

    def __str__(self):
        return f"{self.label} ({self.user})"

    def save(self, *args, **kwargs):
        self.room_code = normalize_room_code(self.room_code)
        super().save(*args, **kwargs)
