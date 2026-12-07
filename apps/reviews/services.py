"""Règles des avis : qui peut noter, achat vérifié, synthèse des notes, modération."""

from django.conf import settings
from django.db.models import Avg, Count, QuerySet
from django.utils import timezone

from apps.catalog.models import Product
from apps.orders.choices import OrderStatus
from apps.orders.models import OrderItem

from .models import ProductReview, ReviewStatus

# Commande remise au client : retirée au comptoir ou livrée.
RECEIVED = (OrderStatus.COLLECTED, OrderStatus.DELIVERED)


def published(queryset: QuerySet[ProductReview] | None = None) -> QuerySet[ProductReview]:
    queryset = ProductReview.objects.all() if queryset is None else queryset
    return queryset.filter(status=ReviewStatus.PUBLISHED)


def has_received(user, product: Product) -> bool:
    return OrderItem.objects.filter(
        order__customer=user, order__status__in=RECEIVED, product=product
    ).exists()


def summary(product: Product) -> dict:
    """Moyenne (1 décimale), nombre et répartition des avis publiés, de 5 à 1 étoile."""
    rows = published(product.reviews.all()).values("rating").annotate(total=Count("id"))
    distribution = {str(star): 0 for star in range(5, 0, -1)}
    for row in rows:
        distribution[str(row["rating"])] = row["total"]
    count = sum(distribution.values())
    average = published(product.reviews.all()).aggregate(avg=Avg("rating"))["avg"]
    return {
        "average": round(average, 1) if average is not None else None,
        "count": count,
        "distribution": distribution,
    }


def premoderation() -> bool:
    return getattr(settings, "REVIEWS_PREMODERATION", True)


def save_review(*, user, product: Product, rating: int, comment: str) -> tuple[ProductReview, bool]:
    """Crée ou met à jour l'avis du client.

    Avec la validation avant publication, un avis nouveau ou modifié repasse « en attente » : la Boutique
    relit chaque texte publié. Sans elle, un avis masqué par la Boutique le reste après modification.
    """
    comment = (comment or "").strip()
    initial = ReviewStatus.PENDING if premoderation() else ReviewStatus.PUBLISHED
    review, created = ProductReview.objects.get_or_create(
        product=product,
        customer=user,
        defaults={
            "rating": rating,
            "comment": comment,
            "verified_purchase": has_received(user, product),
            "status": initial,
        },
    )
    verified = review.verified_purchase or has_received(user, product)
    unchanged = (review.rating, review.comment, review.verified_purchase) == (rating, comment, verified)
    if not created and not unchanged:
        fields = ["rating", "comment", "verified_purchase", "updated_at"]
        text_changed = (review.rating, review.comment) != (rating, comment)
        review.rating = rating
        review.comment = comment
        review.verified_purchase = verified
        if text_changed and premoderation() and review.status != ReviewStatus.PENDING:
            review.status = ReviewStatus.PENDING
            review.moderation_reason = ""
            fields += ["status", "moderation_reason"]
        review.save(update_fields=fields)
    return review, created


def moderate(*, review: ProductReview, actor, status: str | None, reason: str | None, reply: str | None):
    """Publie, refuse ou masque un avis et enregistre la réponse publique de la Boutique."""
    fields = ["updated_at"]
    if status is not None and status != review.status:
        review.status = status
        review.moderated_at = timezone.now()
        review.moderated_by = actor
        fields += ["status", "moderated_at", "moderated_by"]
        if status != ReviewStatus.HIDDEN:
            review.moderation_reason = ""
            fields.append("moderation_reason")
    if reason is not None and review.status == ReviewStatus.HIDDEN:
        review.moderation_reason = reason.strip()
        fields.append("moderation_reason")
    if reply is not None:
        reply = reply.strip()
        if reply != review.reply:
            review.reply = reply
            review.replied_at = timezone.now() if reply else None
            fields += ["reply", "replied_at"]
    review.save(update_fields=list(dict.fromkeys(fields)))
    return review


def author_name(user) -> str:
    """« Awa K. » : prénom et initiale du nom, jamais l'e-mail ni le téléphone."""
    first = (user.first_name or "").strip()
    last = (user.last_name or "").strip()
    if not first and not last:
        return "Client"
    return f"{first} {last[:1]}.".strip() if last else first
