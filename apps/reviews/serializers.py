from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.orders.choices import INTERNAL_AFFILIATIONS

from . import services
from .models import COMMENT_MAX_LENGTH, REPLY_MAX_LENGTH, ReviewStatus


class ReplySerializer(serializers.Serializer):
    text = serializers.CharField()
    replied_at = serializers.DateTimeField()


def _reply(review):
    return {"text": review.reply, "replied_at": review.replied_at} if review.reply else None


class PublicReviewSerializer(serializers.Serializer):
    """Avis affiché sur la fiche produit : prénom + initiale, jamais l'e-mail ni le téléphone."""

    id = serializers.IntegerField()
    rating = serializers.IntegerField()
    comment = serializers.CharField()
    author_name = serializers.SerializerMethodField()
    author_badge = serializers.SerializerMethodField(
        help_text="« Étudiant(e) INP-HB », « Personnel INP-HB » ou vide."
    )
    verified_purchase = serializers.BooleanField()
    created_at = serializers.DateTimeField()
    edited = serializers.SerializerMethodField()
    reply = serializers.SerializerMethodField()

    def get_author_name(self, review) -> str:
        return services.author_name(review.customer)

    def get_author_badge(self, review) -> str:
        profile = getattr(review.customer, "customer_profile", None)
        if profile and profile.affiliation in INTERNAL_AFFILIATIONS:
            return profile.get_affiliation_display()
        return ""

    def get_edited(self, review) -> bool:
        return (review.updated_at - review.created_at).total_seconds() > 60

    @extend_schema_field(ReplySerializer(allow_null=True))
    def get_reply(self, review):
        return _reply(review)


class RatingSummarySerializer(serializers.Serializer):
    average = serializers.FloatField(allow_null=True)
    count = serializers.IntegerField()
    distribution = serializers.DictField(child=serializers.IntegerField(), help_text="Clés « 5 » à « 1 ».")


class MyReviewSerializer(serializers.Serializer):
    """Avis vu par son auteur : statut et motif de masquage inclus."""

    id = serializers.IntegerField()
    product = serializers.SerializerMethodField()
    rating = serializers.IntegerField()
    comment = serializers.CharField()
    verified_purchase = serializers.BooleanField()
    status = serializers.CharField()
    status_label = serializers.CharField(source="get_status_display")
    moderation_reason = serializers.CharField()
    created_at = serializers.DateTimeField()
    updated_at = serializers.DateTimeField()
    reply = serializers.SerializerMethodField()

    @extend_schema_field(serializers.DictField())
    def get_product(self, review):
        return {"id": review.product_id, "slug": review.product.slug, "name": review.product.name}

    @extend_schema_field(ReplySerializer(allow_null=True))
    def get_reply(self, review):
        return _reply(review)


class MyReviewStateSerializer(serializers.Serializer):
    review = MyReviewSerializer(allow_null=True)
    verified_purchase = serializers.BooleanField(help_text="Le client a déjà reçu ce produit.")


class ReviewInputSerializer(serializers.Serializer):
    rating = serializers.IntegerField(min_value=1, max_value=5)
    comment = serializers.CharField(
        max_length=COMMENT_MAX_LENGTH, allow_blank=True, required=False, default="", trim_whitespace=True
    )


class AdminReviewSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    product = serializers.SerializerMethodField()
    customer = serializers.SerializerMethodField()
    rating = serializers.IntegerField()
    comment = serializers.CharField()
    verified_purchase = serializers.BooleanField()
    status = serializers.CharField()
    status_label = serializers.CharField(source="get_status_display")
    moderation_reason = serializers.CharField()
    moderated_at = serializers.DateTimeField(allow_null=True)
    moderated_by = serializers.SerializerMethodField()
    reply = serializers.CharField()
    replied_at = serializers.DateTimeField(allow_null=True)
    created_at = serializers.DateTimeField()
    updated_at = serializers.DateTimeField()

    @extend_schema_field(serializers.DictField())
    def get_product(self, review):
        return {"id": review.product_id, "slug": review.product.slug, "name": review.product.name}

    @extend_schema_field(serializers.DictField())
    def get_customer(self, review):
        user = review.customer
        return {
            "id": user.id,
            "name": f"{user.first_name} {user.last_name}".strip() or user.email,
            "email": user.email,
        }

    def get_moderated_by(self, review) -> str:
        return review.moderated_by.email if review.moderated_by else ""


class AdminReviewUpdateSerializer(serializers.Serializer):
    status = serializers.ChoiceField(
        choices=[(ReviewStatus.PUBLISHED, "Publier"), (ReviewStatus.HIDDEN, "Refuser / masquer")],
        required=False,
    )
    moderation_reason = serializers.CharField(max_length=255, allow_blank=True, required=False)
    reply = serializers.CharField(max_length=REPLY_MAX_LENGTH, allow_blank=True, required=False)

    def validate(self, attrs):
        if attrs.get("status") == ReviewStatus.HIDDEN and not (attrs.get("moderation_reason") or "").strip():
            raise serializers.ValidationError(
                {"moderation_reason": ["Indiquez le motif : il est communiqué à l'auteur de l'avis."]}
            )
        return attrs
