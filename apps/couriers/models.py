"""Livreurs et prises en charge des livraisons.

Deux familles de livreurs, ajoutées par l'administration :
- internes : étudiants ou agents de l'INP-HB, sur les zones « campus » (jusqu'en chambre, ex. G72) ;
- externes : coursiers habituels, sur les zones « ville / intérieur du pays », actifs sur une période
  (date de début et de fin de mission).

Un livreur = un compte du personnel (is_staff) avec le rôle LIVREUR et un profil Courier ; il se
connecte à l'administration et n'y voit que son espace « Mes livraisons ».

Une prise en charge (CourierAssignment) relie une livraison à un livreur. Une seule est en cours par
livraison ; les prises en charge libérées restent dans l'historique (qui a eu quoi, quand, pourquoi).
"""

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from apps.core.models import TimeStampedModel
from apps.core.phone import validate_phone
from apps.orders.models import DeliveryZone, Shipment, _normalized_phone


class CourierKind(models.TextChoices):
    INTERNAL = "internal", "Livreur interne (campus)"
    EXTERNAL = "external", "Livreur externe (longues distances)"


class CourierProfileType(models.TextChoices):
    STUDENT = "student", "Étudiant(e)"
    AGENT = "agent", "Agent INP-HB"
    INDEPENDENT = "independent", "Coursier indépendant"
    COMPANY = "company", "Société de livraison"


INTERNAL_PROFILES = frozenset({CourierProfileType.STUDENT, CourierProfileType.AGENT})


class Vehicle(models.TextChoices):
    FOOT = "foot", "À pied"
    BIKE = "bike", "Vélo"
    MOTORBIKE = "motorbike", "Moto"
    CAR = "car", "Voiture"
    VAN = "van", "Camionnette"


class AssignmentMode(models.TextChoices):
    CLAIMED = "claimed", "Prise par le livreur"
    ASSIGNED = "assigned", "Confiée par l'administration"
    AUTO = "auto", "Répartition automatique"


class Courier(TimeStampedModel):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, verbose_name="compte", on_delete=models.PROTECT, related_name="courier"
    )
    kind = models.CharField("type de livreur", max_length=20, choices=CourierKind.choices)
    profile_type = models.CharField("profil", max_length=20, choices=CourierProfileType.choices)
    company_name = models.CharField("société", max_length=120, blank=True)
    student_number = models.CharField("matricule / n° agent", max_length=30, blank=True)
    phone = models.CharField("téléphone", max_length=20, validators=[validate_phone])
    vehicle = models.CharField("moyen de déplacement", max_length=20, choices=Vehicle.choices)
    zones = models.ManyToManyField(
        DeliveryZone,
        verbose_name="zones couvertes",
        blank=True,
        related_name="couriers",
        help_text="Vide : toutes les zones de son type (campus ou national).",
    )
    max_active_deliveries = models.PositiveSmallIntegerField("livraisons simultanées au maximum", default=3)
    # Activation par l'administration ; disponibilité déclarée par le livreur (en service ou non).
    is_active = models.BooleanField("profil activé", default=True)
    is_available = models.BooleanField("en service", default=False)
    available_since = models.DateTimeField("en service depuis", null=True, blank=True)
    # Externes : période de mission (les internes peuvent aussi en avoir une, ex. année scolaire).
    active_from = models.DateField("actif à partir du", null=True, blank=True)
    active_until = models.DateField("actif jusqu'au", null=True, blank=True)
    notes = models.TextField("notes internes", blank=True)

    class Meta:
        verbose_name = "livreur"
        verbose_name_plural = "livreurs"
        ordering = ["user__last_name", "user__first_name"]
        constraints = [
            models.CheckConstraint(
                condition=Q(active_until__isnull=True)
                | Q(active_from__isnull=True)
                | Q(active_until__gte=F("active_from")),
                name="couriers_period_valid",
            ),
            models.CheckConstraint(
                condition=Q(max_active_deliveries__gte=1), name="couriers_capacity_positive"
            ),
        ]

    def __str__(self):
        return self.full_name or self.user.email

    @property
    def full_name(self) -> str:
        return f"{self.user.first_name} {self.user.last_name}".strip()

    def save(self, *args, **kwargs):
        self.phone = _normalized_phone(self.phone)
        self.student_number = (self.student_number or "").strip().upper()
        super().save(*args, **kwargs)

    def in_active_period(self, day=None) -> bool:
        day = day or timezone.localdate()
        return (self.active_from is None or self.active_from <= day) and (
            self.active_until is None or day <= self.active_until
        )

    @property
    def period_state(self) -> str:
        """« upcoming », « current » ou « expired » (période de mission)."""
        today = timezone.localdate()
        if self.active_from and today < self.active_from:
            return "upcoming"
        if self.active_until and today > self.active_until:
            return "expired"
        return "current"

    @property
    def can_work(self) -> bool:
        """Profil activé, compte actif et dans sa période : peut se connecter et livrer."""
        return self.is_active and self.user.is_active and self.in_active_period()


class AssignmentQuerySet(models.QuerySet):
    def current(self):
        """Prises en charge non libérées (en cours ou terminées par une livraison)."""
        return self.filter(released_at__isnull=True)

    def open(self):
        """En cours : ni libérées, ni terminées."""
        return self.filter(released_at__isnull=True, completed_at__isnull=True)


class CourierAssignment(TimeStampedModel):
    shipment = models.ForeignKey(
        Shipment, verbose_name="livraison", on_delete=models.CASCADE, related_name="assignments"
    )
    courier = models.ForeignKey(
        Courier, verbose_name="livreur", on_delete=models.PROTECT, related_name="assignments"
    )
    mode = models.CharField("mode", max_length=20, choices=AssignmentMode.choices)
    assigned_at = models.DateTimeField("prise en charge le")
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="confiée par",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    picked_up_at = models.DateTimeField("colis récupéré le", null=True, blank=True)
    completed_at = models.DateTimeField("terminée le", null=True, blank=True)
    released_at = models.DateTimeField("libérée le", null=True, blank=True)
    release_reason = models.CharField("motif de libération", max_length=255, blank=True)
    score = models.FloatField("score de répartition", null=True, blank=True)

    objects = AssignmentQuerySet.as_manager()

    class Meta:
        verbose_name = "prise en charge"
        verbose_name_plural = "prises en charge"
        ordering = ["-assigned_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["shipment"],
                condition=Q(released_at__isnull=True),
                name="couriers_one_current_assignment",
            ),
            models.CheckConstraint(
                condition=Q(released_at__isnull=True) | ~Q(release_reason=""),
                name="couriers_release_has_reason",
            ),
        ]

    def __str__(self):
        return f"{self.shipment} → {self.courier}"
