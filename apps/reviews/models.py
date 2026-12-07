"""Avis client sur un produit : un avis par compte et par produit, modifiable par son auteur.

Validation avant publication (REVIEWS_PREMODERATION) : un avis nouveau ou modifié attend l'accord de la
Boutique, qui peut aussi le refuser ou le masquer (motif communiqué à l'auteur) et y répondre publiquement.
« Achat vérifié » : l'auteur a retiré ou reçu ce produit dans une commande de son compte.
"""

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from apps.catalog.models import Product
from apps.core.models import TimeStampedModel

COMMENT_MAX_LENGTH = 1000
REPLY_MAX_LENGTH = 1000


class ReviewStatus(models.TextChoices):
    PENDING = "pending", "En attente de validation"
    PUBLISHED = "published", "Publié"
    HIDDEN = "hidden", "Non publié"


class ProductReview(TimeStampedModel):
    product = models.ForeignKey(
        Product, verbose_name="produit", on_delete=models.CASCADE, related_name="reviews"
    )
    # Suppression du compte = suppression de ses avis (données personnelles).
    customer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="client",
        on_delete=models.CASCADE,
        related_name="product_reviews",
    )
    rating = models.PositiveSmallIntegerField("note", validators=[MinValueValidator(1), MaxValueValidator(5)])
    comment = models.TextField("commentaire", max_length=COMMENT_MAX_LENGTH, blank=True)
    verified_purchase = models.BooleanField("achat vérifié", default=False)
    status = models.CharField(
        "statut", max_length=12, choices=ReviewStatus.choices, default=ReviewStatus.PENDING, db_index=True
    )
    moderation_reason = models.CharField("motif du refus", max_length=255, blank=True)
    moderated_at = models.DateTimeField("modéré le", null=True, blank=True)
    moderated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="modéré par",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    reply = models.TextField("réponse de la Boutique", max_length=REPLY_MAX_LENGTH, blank=True)
    replied_at = models.DateTimeField("réponse le", null=True, blank=True)

    class Meta:
        verbose_name = "avis client"
        verbose_name_plural = "avis clients"
        ordering = ("-created_at",)
        constraints = [
            models.UniqueConstraint(fields=("product", "customer"), name="review_one_per_customer"),
            models.CheckConstraint(
                condition=models.Q(rating__gte=1, rating__lte=5), name="review_rating_1_5"
            ),
        ]
        indexes = [models.Index(fields=("product", "status", "-created_at"))]

    def __str__(self):
        return f"{self.product} — {self.rating}/5"

    @property
    def is_published(self) -> bool:
        return self.status == ReviewStatus.PUBLISHED
