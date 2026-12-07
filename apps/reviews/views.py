"""Avis clients.

Public   : GET /products/{slug}/reviews/          avis publiés + synthèse des notes
Client   : GET /me/reviews/                        mes avis (statut, motif de masquage, réponse)
           GET|PUT|DELETE /me/reviews/{slug}/      mon avis sur un produit
Admin    : GET /admin/reviews/, GET|PATCH /admin/reviews/{id}/   modération (reviews.manage)
"""

from django.conf import settings
from django.db.models import Q
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework import mixins, status
from rest_framework.generics import ListAPIView
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle

from apps.accounts.capabilities import REVIEWS_MANAGE
from apps.audit.viewsets import AdminViewSet
from apps.catalog import selectors
from apps.core.exceptions import BusinessError
from apps.customers.views import CustomerView

from . import services
from .models import ProductReview, ReviewStatus
from .serializers import (
    AdminReviewSerializer,
    AdminReviewUpdateSerializer,
    MyReviewSerializer,
    MyReviewStateSerializer,
    PublicReviewSerializer,
    RatingSummarySerializer,
    ReviewInputSerializer,
)

TAGS = ["Avis clients"]
ADMIN_TAGS = ["Admin — Avis clients"]
ORDERINGS = {
    "recent": ("-created_at",),
    "best": ("-rating", "-created_at"),
    "worst": ("rating", "-created_at"),
}


class ReviewsDisabled(BusinessError):
    status_code, code = 404, "feature_disabled"


def reviews_enabled() -> bool:
    return settings.REVIEWS_ENABLED and settings.CUSTOMER_ACCOUNTS_ENABLED


class _ReviewsEnabledMixin:
    def initial(self, request, *args, **kwargs):
        if not reviews_enabled():
            raise ReviewsDisabled("Les avis clients ne sont pas ouverts.")
        super().initial(request, *args, **kwargs)


class ReviewWriteThrottle(UserRateThrottle):
    scope = "review_write"


def _visible_product(slug: str):
    return get_object_or_404(selectors.visible_products(), slug=slug)


@extend_schema(
    tags=TAGS,
    summary="Avis publiés d'un produit",
    parameters=[
        OpenApiParameter("ordering", OpenApiTypes.STR, enum=list(ORDERINGS)),
        OpenApiParameter("rating", OpenApiTypes.INT, description="Uniquement les avis de 1 à 5 étoiles"),
    ],
    responses={200: OpenApiResponse(description="{summary, count, next, previous, results}")},
)
class ProductReviewListView(_ReviewsEnabledMixin, ListAPIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    serializer_class = PublicReviewSerializer

    def get_queryset(self):
        self.product = _visible_product(self.kwargs["slug"])
        queryset = services.published(self.product.reviews.all()).select_related(
            "customer", "customer__customer_profile"
        )
        rating = self.request.query_params.get("rating")
        if rating in {"1", "2", "3", "4", "5"}:
            queryset = queryset.filter(rating=int(rating))
        ordering = ORDERINGS.get(self.request.query_params.get("ordering") or "", ORDERINGS["recent"])
        return queryset.order_by(*ordering)

    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        response.data = {
            "summary": RatingSummarySerializer(services.summary(self.product)).data,
            **response.data,
        }
        return response


class MyReviewListView(_ReviewsEnabledMixin, CustomerView):
    @extend_schema(tags=TAGS, summary="Mes avis", responses=MyReviewSerializer(many=True))
    def get(self, request):
        reviews = ProductReview.objects.filter(customer=request.user).select_related("product")
        return Response(MyReviewSerializer(reviews, many=True).data)


class MyProductReviewView(_ReviewsEnabledMixin, CustomerView):
    def get_throttles(self):
        if self.request.method in ("PUT", "DELETE"):
            return [ReviewWriteThrottle()]
        return super().get_throttles()

    def _state(self, user, product, review):
        verified = bool(review and review.verified_purchase) or services.has_received(user, product)
        return {"review": review, "verified_purchase": verified}

    @extend_schema(tags=TAGS, summary="Mon avis sur un produit", responses=MyReviewStateSerializer)
    def get(self, request, slug):
        product = _visible_product(slug)
        review = ProductReview.objects.filter(product=product, customer=request.user).first()
        return Response(MyReviewStateSerializer(self._state(request.user, product, review)).data)

    @extend_schema(
        tags=TAGS,
        summary="Publier ou modifier mon avis",
        request=ReviewInputSerializer,
        responses={200: MyReviewStateSerializer, 201: MyReviewStateSerializer},
    )
    def put(self, request, slug):
        product = _visible_product(slug)
        if product.is_coming_soon:
            raise BusinessError("Ce produit n'est pas encore disponible : il ne peut pas être noté.")
        serializer = ReviewInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        review, created = services.save_review(
            user=request.user, product=product, **serializer.validated_data
        )
        return Response(
            MyReviewStateSerializer(self._state(request.user, product, review)).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )

    @extend_schema(tags=TAGS, summary="Supprimer mon avis", responses={204: None})
    def delete(self, request, slug):
        product = _visible_product(slug)
        ProductReview.objects.filter(product=product, customer=request.user).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


@extend_schema(tags=ADMIN_TAGS)
class AdminReviewViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, AdminViewSet):
    required_capabilities = {
        "GET": REVIEWS_MANAGE,
        "HEAD": REVIEWS_MANAGE,
        "OPTIONS": REVIEWS_MANAGE,
        "PATCH": REVIEWS_MANAGE,
    }
    serializer_class = AdminReviewSerializer
    filter_backends = []
    http_method_names = ["get", "patch", "head", "options"]

    def get_queryset(self):
        queryset = ProductReview.objects.select_related("product", "customer", "moderated_by")
        if self.action != "list":
            return queryset
        params = self.request.query_params
        if params.get("status") in ReviewStatus.values:
            queryset = queryset.filter(status=params["status"])
        if params.get("rating") in {"1", "2", "3", "4", "5"}:
            queryset = queryset.filter(rating=int(params["rating"]))
        if params.get("max_rating") in {"1", "2", "3", "4"}:
            queryset = queryset.filter(rating__lte=int(params["max_rating"]))
        if params.get("replied") in {"true", "false"}:
            queryset = (
                queryset.exclude(reply="") if params["replied"] == "true" else queryset.filter(reply="")
            )
        if params.get("product"):
            queryset = queryset.filter(product__slug=params["product"])
        search = (params.get("search") or "").strip()
        if search:
            queryset = queryset.filter(
                Q(comment__icontains=search)
                | Q(product__name__icontains=search)
                | Q(customer__email__icontains=search)
                | Q(customer__first_name__icontains=search)
                | Q(customer__last_name__icontains=search)
            )
        return queryset.order_by("-created_at")

    @extend_schema(
        summary="Avis clients à modérer",
        parameters=[
            OpenApiParameter("status", OpenApiTypes.STR, enum=ReviewStatus.values),
            OpenApiParameter("rating", OpenApiTypes.INT),
            OpenApiParameter("max_rating", OpenApiTypes.INT, description="Note maximale (avis négatifs)"),
            OpenApiParameter("replied", OpenApiTypes.BOOL),
            OpenApiParameter("product", OpenApiTypes.STR, description="Slug du produit"),
            OpenApiParameter("search", OpenApiTypes.STR, description="Commentaire, produit ou client"),
        ],
    )
    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        all_reviews = ProductReview.objects.all()
        response.data = {
            "stats": {
                "pending": all_reviews.filter(status=ReviewStatus.PENDING).count(),
                "published": all_reviews.filter(status=ReviewStatus.PUBLISHED).count(),
                "hidden": all_reviews.filter(status=ReviewStatus.HIDDEN).count(),
                "unanswered_low": all_reviews.filter(
                    status=ReviewStatus.PUBLISHED, rating__lte=2, reply=""
                ).count(),
            },
            **response.data,
        }
        return response

    @extend_schema(
        summary="Valider, refuser, masquer ou répondre",
        request=AdminReviewUpdateSerializer,
        responses=AdminReviewSerializer,
    )
    def partial_update(self, request, *args, **kwargs):
        review = self.get_object()
        serializer = AdminReviewUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        before = {"status": review.status, "reply": review.reply}
        services.moderate(
            review=review,
            actor=request.user,
            status=data.get("status"),
            reason=data.get("moderation_reason"),
            reply=data.get("reply"),
        )
        changes = {
            key: [before[key], getattr(review, key)] for key in before if before[key] != getattr(review, key)
        }
        if changes:
            self.audit("review.moderate", review, changes)
        return Response(AdminReviewSerializer(review).data)
