"""Commandes — API d'administration (/api/v1/admin/orders/) : liste, détail, statuts, retrait au comptoir.

Lecture : orders.view. Toute écriture (statut, remise, note interne) : orders.manage. Une commande ne
se crée ni ne se supprime ici (D.4).
"""

from django.db.models import Prefetch
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import mixins
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.accounts.capabilities import ORDERS_MANAGE, ORDERS_VIEW, admin_caps
from apps.audit.viewsets import AdminViewSet
from apps.orders import delivery, selectors, services
from apps.orders.filters import AdminOrderFilter
from apps.orders.models import OrderItem
from apps.orders.serializers.admin import (
    AdminOrderDetailSerializer,
    AdminOrderListSerializer,
    InternalNoteSerializer,
    OrderStatusChangeSerializer,
    PickupLookupSerializer,
    ShipmentEventCreateSerializer,
    ShipmentUpdateSerializer,
    VerifyPickupSerializer,
)

TAGS = ["Admin — Commandes"]
UUID_REGEX = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"


@extend_schema(tags=TAGS)
class AdminOrderViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, AdminViewSet):
    required_capabilities = admin_caps(ORDERS_VIEW, ORDERS_MANAGE)
    # Rechercher une commande par son code de retrait est une lecture (POST : le code ne va pas dans l'URL).
    action_capabilities = {"pickup_lookup": ORDERS_VIEW}
    filter_backends = [DjangoFilterBackend]
    filterset_class = AdminOrderFilter
    lookup_value_regex = UUID_REGEX
    http_method_names = ["get", "post", "patch", "head", "options"]

    def get_queryset(self):
        if self.action == "list":
            items = (
                OrderItem.objects.select_related("product").prefetch_related("product__images").order_by("id")
            )
            return selectors.admin_order_list_queryset().prefetch_related(Prefetch("items", queryset=items))
        return selectors.admin_order_detail_queryset()

    def get_serializer_class(self):
        return AdminOrderListSerializer if self.action == "list" else AdminOrderDetailSerializer

    def _respond(self, order):
        fresh = selectors.admin_order_detail_queryset().get(pk=order.pk)
        return Response(AdminOrderDetailSerializer(fresh, context=self.get_serializer_context()).data)

    @extend_schema(
        summary="Liste des commandes",
        description="Réponse paginée + `meta.status_counts` (effectifs par statut, hors filtre de statut).",
    )
    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        params = request.query_params.copy()
        params.pop("status", None)
        unfiltered_status = AdminOrderFilter(params, queryset=self.get_queryset(), request=request).qs
        page = self.paginate_queryset(queryset)
        response = self.get_paginated_response(self.get_serializer(page, many=True).data)
        response.data["meta"] = {"status_counts": selectors.status_counts(unfiltered_status)}
        return response

    @extend_schema(summary="Détail d'une commande")
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    @extend_schema(
        summary="Note interne",
        request=InternalNoteSerializer,
        responses=AdminOrderDetailSerializer,
    )
    def partial_update(self, request, *args, **kwargs):
        order = self.get_object()
        serializer = InternalNoteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.update_internal_note(
            order=order,
            internal_note=serializer.validated_data["internal_note"],
            user=request.user,
            request=request,
        )
        return self._respond(order)

    @extend_schema(
        summary="Changer le statut",
        request=OrderStatusChangeSerializer,
        responses={
            200: AdminOrderDetailSerializer,
            400: OpenApiResponse(description="validation_error ou invalid_pickup_code"),
            409: OpenApiResponse(description="invalid_status_transition"),
        },
    )
    @action(detail=True, methods=["patch"], url_path="status")
    def change_status(self, request, pk=None):
        order = self.get_object()
        serializer = OrderStatusChangeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        order = services.change_order_status(
            order=order,
            to_status=data["status"],
            user=request.user,
            note=data["note"],
            reason=data["reason"],
            pickup_code=data["pickup_code"],
            request=request,
        )
        return self._respond(order)

    @extend_schema(
        summary="Retrouver une commande au comptoir",
        description="Code de retrait saisi (`code`) ou contenu du QR de retrait (`payload`).",
        request=PickupLookupSerializer,
        responses={200: AdminOrderDetailSerializer, 404: OpenApiResponse(description="not_found")},
    )
    @action(detail=False, methods=["post"], url_path="pickup-lookup")
    def pickup_lookup(self, request):
        serializer = PickupLookupSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        order = services.find_order_for_pickup(
            code=serializer.validated_data.get("code"), payload=serializer.validated_data.get("payload")
        )
        return self._respond(order)

    @extend_schema(
        summary="Valider la remise au client",
        request=VerifyPickupSerializer,
        responses={
            200: AdminOrderDetailSerializer,
            400: OpenApiResponse(description="invalid_pickup_code"),
            409: OpenApiResponse(description="invalid_status_transition : commande pas prête"),
        },
    )
    @action(detail=True, methods=["post"], url_path="verify-pickup")
    def verify_pickup(self, request, pk=None):
        order = self.get_object()
        serializer = VerifyPickupSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        order = services.verify_pickup(
            order=order,
            pickup_code=serializer.validated_data["pickup_code"],
            user=request.user,
            request=request,
        )
        return self._respond(order)

    # --- Livraison -------------------------------------------------------------------------------

    @extend_schema(
        summary="Expédition : lire (GET) ou compléter (PATCH)",
        description=(
            "Transporteur, numéro et lien de suivi, livreur, date estimée, correction d'adresse. "
            "409 not_a_delivery pour un retrait en boutique, shipment_closed une fois la livraison terminée."
        ),
        request=ShipmentUpdateSerializer,
        responses={200: AdminOrderDetailSerializer},
    )
    @action(detail=True, methods=["get", "patch"], url_path="shipment")
    def shipment(self, request, pk=None):
        order = self.get_object()
        if request.method == "PATCH":
            serializer = ShipmentUpdateSerializer(data=request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            delivery.update_shipment(
                order=order, data=serializer.validated_data, user=request.user, request=request
            )
        elif not hasattr(order, "shipment"):
            delivery._shipment_of(order)  # 409 not_a_delivery
        return self._respond(order)

    @extend_schema(
        summary="Ajouter une étape au suivi de livraison",
        description=(
            "Fait avancer la commande : remis au livreur / en route → Expédiée, livrée → Livrée, "
            "retournée / annulée → Annulée (motif obligatoire, stock remis en vente)."
        ),
        request=ShipmentEventCreateSerializer,
        responses={200: AdminOrderDetailSerializer},
    )
    @action(detail=True, methods=["post"], url_path="shipment/events")
    def shipment_events(self, request, pk=None):
        order = self.get_object()
        serializer = ShipmentEventCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        delivery.add_shipment_event(
            order=order, user=request.user, request=request, **serializer.validated_data
        )
        return self._respond(order)
