"""Clients ayant un compte — API d'administration (/api/v1/admin/customers/), lecture seule (orders.view).

Les achats sans compte n'y figurent pas : ils restent dans les commandes.
"""

from django.contrib.auth import get_user_model
from django.db.models import Count, F, Max, Prefetch, Q, Sum, Value
from django.db.models.functions import Coalesce
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, serializers
from rest_framework.response import Response

from apps.accounts.capabilities import ORDERS_VIEW
from apps.audit.viewsets import AdminViewSet
from apps.orders.choices import OrderStatus
from apps.orders.models import OrderItem

from . import services
from .serializers import (
    AddressSerializer,
    CustomerSerializer,
    OrderItemPreviewSerializer,
    PurchaseHistorySerializer,
)

User = get_user_model()
TAGS = ["Admin — Clients"]
ORDERINGS = {
    "-last_order_at": ("-last_order_at", "-date_joined"),
    "-total_ordered_xof": ("-total_ordered_xof", "-date_joined"),
    "-date_joined": ("-date_joined",),
}


class AdminCustomerRowSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    email = serializers.EmailField()
    civility = serializers.CharField(source="customer_profile.civility")
    civility_label = serializers.CharField(source="customer_profile.get_civility_display")
    first_name = serializers.CharField()
    last_name = serializers.CharField()
    phone = serializers.CharField()
    date_joined = serializers.DateTimeField()
    marketing_consent = serializers.BooleanField(source="customer_profile.marketing_consent")
    affiliation = serializers.CharField(source="customer_profile.affiliation")
    affiliation_label = serializers.CharField(source="customer_profile.get_affiliation_display")
    orders_count = serializers.IntegerField()
    collected_orders_count = serializers.IntegerField()
    total_ordered_xof = serializers.IntegerField()
    savings_xof = serializers.IntegerField()
    last_order_at = serializers.DateTimeField(allow_null=True)


class AdminCustomerOrderSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    public_reference = serializers.CharField()
    created_at = serializers.DateTimeField()
    status = serializers.CharField()
    status_label = serializers.CharField(source="get_status_display")
    payment_status = serializers.CharField()
    payment_status_label = serializers.CharField(source="get_payment_status_display")
    total_xof = serializers.IntegerField()
    discount_xof = serializers.IntegerField()
    promo_code = serializers.SerializerMethodField()
    items = OrderItemPreviewSerializer(many=True, help_text="Articles commandés, avec leur photo.")

    def get_promo_code(self, order) -> str | None:
        return None  # codes promo : Phase 2


def _queryset():
    live = ~Q(orders__status=OrderStatus.CANCELLED)
    return (
        User.objects.filter(is_staff=False, customer_profile__isnull=False)
        .select_related("customer_profile")
        .annotate(
            orders_count=Count("orders", filter=live, distinct=True),
            collected_orders_count=Count(
                "orders", filter=Q(orders__status=OrderStatus.COLLECTED), distinct=True
            ),
            total_ordered_xof=Coalesce(Sum("orders__total_xof", filter=live), Value(0)),
            savings_xof=Coalesce(Sum("orders__discount_xof", filter=live), Value(0)),
            last_order_at=Max("orders__created_at", filter=live),
        )
    )


@extend_schema(tags=TAGS)
class AdminCustomerViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, AdminViewSet):
    required_capabilities = {"GET": ORDERS_VIEW, "HEAD": ORDERS_VIEW, "OPTIONS": ORDERS_VIEW}
    serializer_class = AdminCustomerRowSerializer
    filter_backends = []

    def get_queryset(self):
        queryset = _queryset()
        if self.action != "list":
            return queryset
        search = (self.request.query_params.get("search") or "").strip()
        if search:
            digits = "".join(ch for ch in search if ch.isdigit())
            condition = (
                Q(email__icontains=search) | Q(first_name__icontains=search) | Q(last_name__icontains=search)
            )
            if len(digits) >= 4:
                condition |= Q(phone__contains=digits[-10:])
            queryset = queryset.filter(condition)
        ordering = ORDERINGS.get(self.request.query_params.get("ordering") or "", ORDERINGS["-last_order_at"])
        return queryset.order_by(*(F(f[1:]).desc(nulls_last=True) for f in ordering))

    @extend_schema(
        summary="Clients ayant un compte",
        parameters=[
            OpenApiParameter("search", OpenApiTypes.STR, description="Nom, e-mail ou téléphone"),
            OpenApiParameter("ordering", OpenApiTypes.STR, enum=list(ORDERINGS)),
        ],
    )
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @extend_schema(
        summary="Fiche client : profil, historique et commandes", responses={200: OpenApiTypes.OBJECT}
    )
    def retrieve(self, request, *args, **kwargs):
        user = self.get_object()
        items = OrderItem.objects.select_related("product").prefetch_related("product__images").order_by("id")
        orders = (
            services.customer_orders(user)
            .prefetch_related(Prefetch("items", queryset=items))
            .order_by("-created_at")
        )
        return Response(
            {
                "customer": CustomerSerializer(user).data,
                "history": PurchaseHistorySerializer(
                    services.purchase_history(user), context={"request": request}
                ).data,
                "orders": AdminCustomerOrderSerializer(orders, many=True, context={"request": request}).data,
                "addresses": AddressSerializer(
                    user.addresses.select_related("zone", "campus_place"), many=True
                ).data,
            }
        )
