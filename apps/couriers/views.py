"""API des livraisons.

Administration (/api/v1/admin/delivery/…) : réglages, zones et lieux, livreurs, tableau de bord temps
réel (file d'attente, tournées, charge des livreurs), affectation et répartition automatique.
Lecture : delivery.view ; écriture : delivery.manage.

Espace livreur (/api/v1/admin/courier/…) : capacité courier.panel ET profil livreur. Le livreur voit la
file de ses zones, prend une commande, puis déclare récupéré → en route → livré (code du client).
"""

from django.db.models import Count, Exists, OuterRef, Prefetch, Q, Sum
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import mixins, status
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.accounts.capabilities import COURIER_PANEL, DELIVERY_MANAGE, DELIVERY_VIEW, admin_caps
from apps.audit.services import log_action
from apps.audit.viewsets import AdminAPIView, AdminModelViewSet, AdminViewSet
from apps.core.models import SiteSettings
from apps.orders.choices import OrderStatus
from apps.orders.models import CampusPlace, DeliveryZone, OrderItem, Shipment

from . import services
from .models import AssignmentMode, Courier, CourierAssignment
from .serializers import (
    AssignSerializer,
    AvailabilitySerializer,
    CampusPlaceSerializer,
    CourierSerializer,
    CourierStepSerializer,
    CourierUpdateSerializer,
    CourierWriteSerializer,
    DeliverySettingsSerializer,
    DeliveryZoneSerializer,
    ReasonSerializer,
    candidate_dict,
    delivery_card,
)

TAGS = ["Admin — Livraisons"]
COURIER_TAGS = ["Espace livreur"]
UUID_REGEX = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
DELIVERY_CAPS = admin_caps(DELIVERY_VIEW, DELIVERY_MANAGE)


def _items_queryset():
    """Articles des cartes de livraison : nom, variante, quantité et photo (le livreur reconnaît le colis)."""
    return OrderItem.objects.select_related("product").prefetch_related("product__images").order_by("id")


def _items_prefetch():
    return Prefetch("order__items", queryset=_items_queryset())


def _cards(shipments, *, contact=True) -> list[dict]:
    shipments = list(shipments)
    current = {
        a.shipment_id: a
        for a in CourierAssignment.objects.current()
        .filter(shipment__in=shipments)
        .select_related("courier__user")
    }
    return [delivery_card(s, assignment=current.get(s.pk), contact=contact) for s in shipments]


# --- Réglages ---------------------------------------------------------------------------------


@extend_schema(tags=TAGS)
class DeliverySettingsView(AdminAPIView):
    required_capabilities = DELIVERY_CAPS

    @extend_schema(summary="Réglages de la livraison", responses=DeliverySettingsSerializer)
    def get(self, request):
        return Response(DeliverySettingsSerializer(SiteSettings.load()).data)

    @extend_schema(
        summary="Ouvrir / fermer la livraison et ses familles (campus, hors campus), répartition auto",
        request=DeliverySettingsSerializer,
        responses=DeliverySettingsSerializer,
    )
    def patch(self, request):
        site = SiteSettings.load()
        serializer = DeliverySettingsSerializer(site, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        changes = {
            name: [getattr(site, name), value]
            for name, value in serializer.validated_data.items()
            if getattr(site, name) != value
        }
        serializer.save()
        if changes:
            log_action(
                actor=request.user, action="delivery.settings", obj=site, changes=changes, request=request
            )
            if changes.get("auto_dispatch_enabled", [None, False])[1]:
                services.dispatch_queue(user=request.user, mode=AssignmentMode.AUTO, request=request)
        return Response(DeliverySettingsSerializer(SiteSettings.load()).data)


@extend_schema(tags=TAGS)
class DeliveryZoneViewSet(AdminModelViewSet):
    """Zones (campus / national) : frais, délais ; désactiver plutôt que supprimer."""

    required_capabilities = DELIVERY_CAPS
    serializer_class = DeliveryZoneSerializer
    pagination_class = None
    http_method_names = ["get", "post", "patch", "head", "options"]

    def get_queryset(self):
        return (
            DeliveryZone.objects.annotate(couriers_count=Count("couriers", distinct=True))
            .prefetch_related("places")
            .order_by("kind", "position", "name")
        )


@extend_schema(tags=TAGS)
class CampusPlaceViewSet(AdminModelViewSet):
    required_capabilities = DELIVERY_CAPS
    serializer_class = CampusPlaceSerializer
    pagination_class = None
    http_method_names = ["get", "post", "patch", "head", "options"]
    queryset = CampusPlace.objects.select_related("zone").order_by("zone", "position", "name")


# --- Livreurs ---------------------------------------------------------------------------------


@extend_schema(tags=TAGS)
class CourierViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, AdminViewSet):
    required_capabilities = DELIVERY_CAPS
    serializer_class = CourierSerializer
    pagination_class = None
    http_method_names = ["get", "post", "patch", "head", "options"]

    def get_queryset(self):
        queryset = Courier.objects.select_related("user").prefetch_related("zones")
        params = self.request.query_params
        if params.get("kind"):
            queryset = queryset.filter(kind=params["kind"])
        if params.get("search"):
            term = params["search"].strip()
            queryset = queryset.filter(
                Q(user__first_name__icontains=term)
                | Q(user__last_name__icontains=term)
                | Q(user__email__icontains=term)
                | Q(phone__icontains=term)
                | Q(company_name__icontains=term)
            )
        return queryset

    def get_serializer_context(self):
        return {**super().get_serializer_context(), "stats": services.courier_stats()}

    def _respond(self, courier, extra=None, status_code=status.HTTP_200_OK):
        fresh = self.get_queryset().get(pk=courier.pk)
        data = CourierSerializer(fresh, context=self.get_serializer_context()).data
        return Response({**data, **(extra or {})}, status=status_code)

    @extend_schema(
        summary="Ajouter un livreur",
        description="Crée son compte (rôle Livreur) ; le mot de passe temporaire n'est renvoyé qu'une fois.",
        request=CourierWriteSerializer,
        responses={201: CourierSerializer},
    )
    def create(self, request):
        serializer = CourierWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        courier, password = services.create_courier(
            data=serializer.validated_data, user=request.user, request=request
        )
        return self._respond(courier, {"temporary_password": password}, status.HTTP_201_CREATED)

    @extend_schema(
        summary="Modifier un livreur (activation, période, zones…)", request=CourierUpdateSerializer
    )
    def partial_update(self, request, pk=None):
        courier = self.get_object()
        serializer = CourierUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        services.update_courier(
            courier=courier, data=serializer.validated_data, user=request.user, request=request
        )
        return self._respond(courier)

    @extend_schema(summary="Nouveau mot de passe temporaire", request=None)
    @action(detail=True, methods=["post"], url_path="reset-password")
    def reset_password(self, request, pk=None):
        courier = self.get_object()
        password = services.reset_courier_password(courier=courier, user=request.user, request=request)
        return self._respond(courier, {"temporary_password": password})

    @extend_schema(summary="Courses du livreur (en cours et historique)", responses=OpenApiTypes.OBJECT)
    @action(detail=True, methods=["get"], url_path="assignments")
    def assignments(self, request, pk=None):
        courier = self.get_object()
        rows = (
            CourierAssignment.objects.filter(courier=courier)
            .select_related("shipment__order", "shipment__zone", "shipment__campus_place", "courier__user")
            .prefetch_related(Prefetch("shipment__order__items", queryset=_items_queryset()))
            .order_by("-assigned_at")[:100]
        )
        return Response(
            [
                {
                    **delivery_card(row.shipment, assignment=row),
                    "released_at": row.released_at,
                    "release_reason": row.release_reason,
                }
                for row in rows
            ]
        )


# --- Tableau de bord et répartition -----------------------------------------------------------


@extend_schema(tags=TAGS)
class DeliveryBoardView(AdminAPIView):
    """Vue temps réel (rafraîchie par l'admin toutes les quelques secondes)."""

    required_capabilities = DELIVERY_CAPS

    @extend_schema(summary="Tableau de bord des livraisons", responses=OpenApiTypes.OBJECT)
    def get(self, request):
        today = timezone.localdate()
        context = services.DispatchContext.build(available_only=True)
        queue = list(services.queue_queryset().prefetch_related(_items_prefetch()))
        in_progress = list(
            services.delivery_shipments()
            .filter(Exists(CourierAssignment.objects.open().filter(shipment=OuterRef("pk"))))
            .prefetch_related(_items_prefetch())
            .order_by("order__ready_at")
        )
        preparing = (
            services.delivery_shipments()
            .filter(order__status__in=[OrderStatus.PENDING, OrderStatus.PREPARING])
            .count()
        )
        queue_cards = []
        for shipment, card in zip(queue, _cards(queue), strict=True):
            card["suggestions"] = [candidate_dict(c) for c in context.candidates(shipment)[:3]]
            queue_cards.append(card)
        couriers = Courier.objects.select_related("user").prefetch_related("zones")
        stats = services.courier_stats()
        courier_rows = CourierSerializer(couriers, many=True, context={"stats": stats}).data
        open_by_courier: dict[int, list[str]] = {}
        for assignment in CourierAssignment.objects.open().select_related("shipment__order"):
            open_by_courier.setdefault(assignment.courier_id, []).append(
                assignment.shipment.order.public_reference
            )
        for row in courier_rows:
            row["deliveries"] = open_by_courier.get(row["id"], [])
        delivered_today = Shipment.objects.filter(delivered_at__date=today).count()
        revenue_today = (
            Shipment.objects.filter(delivered_at__date=today).aggregate(total=Sum("fee_xof"))["total"] or 0
        )
        return Response(
            {
                "generated_at": timezone.now(),
                "settings": DeliverySettingsSerializer(SiteSettings.load()).data,
                "counts": {
                    "preparing": preparing,
                    "queue": len(queue),
                    "in_progress": len(in_progress),
                    "delivered_today": delivered_today,
                    "fees_today_xof": revenue_today,
                    "couriers_available": sum(1 for c in courier_rows if c["is_available"] and c["can_work"]),
                    "couriers_active": sum(1 for c in courier_rows if c["can_work"]),
                },
                "queue": queue_cards,
                "in_progress": _cards(in_progress),
                "couriers": courier_rows,
            }
        )


def _shipment_for_order(order_id) -> Shipment:
    return get_object_or_404(
        services.delivery_shipments().prefetch_related(_items_prefetch()), order_id=order_id
    )


@extend_schema(tags=TAGS)
class DeliveryDispatchViewSet(AdminViewSet):
    """Affectation d'une livraison : suggestions, confier, réaffecter, remettre dans la file."""

    required_capabilities = DELIVERY_CAPS
    lookup_field = "order_id"
    lookup_value_regex = UUID_REGEX

    def _card(self, shipment):
        shipment = _shipment_for_order(shipment.order_id)
        return Response(_cards([shipment])[0])

    @extend_schema(summary="Livreurs suggérés (score expliqué)", responses=OpenApiTypes.OBJECT)
    @action(detail=True, methods=["get"])
    def suggestions(self, request, order_id=None):
        shipment = _shipment_for_order(order_id)
        include_off = request.query_params.get("all") == "1"
        return Response(
            [
                candidate_dict(c)
                for c in services.suggestions(shipment, limit=10, available_only=not include_off)
            ]
        )

    @extend_schema(
        summary="Confier (ou réaffecter) à un livreur",
        request=AssignSerializer,
        responses=OpenApiTypes.OBJECT,
    )
    @action(detail=True, methods=["post"])
    def assign(self, request, order_id=None):
        shipment = _shipment_for_order(order_id)
        serializer = AssignSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        if services.current_assignment(shipment):
            services.reassign(
                shipment=shipment,
                courier=data["courier"],
                reason=data["reason"],
                user=request.user,
                request=request,
            )
        else:
            services.assign(
                shipment=shipment,
                courier=data["courier"],
                mode=AssignmentMode.ASSIGNED,
                user=request.user,
                force=data["force"],
                request=request,
            )
        return self._card(shipment)

    @extend_schema(
        summary="Remettre dans la file d'attente", request=ReasonSerializer, responses=OpenApiTypes.OBJECT
    )
    @action(detail=True, methods=["post"])
    def release(self, request, order_id=None):
        shipment = _shipment_for_order(order_id)
        serializer = ReasonSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.release(
            shipment=shipment, reason=serializer.validated_data["reason"], user=request.user, request=request
        )
        return self._card(shipment)

    @extend_schema(
        summary="Répartir toute la file automatiquement",
        description="La plus ancienne commande d'abord, au livreur disponible le mieux classé.",
        request=None,
        responses=OpenApiTypes.OBJECT,
    )
    @action(detail=False, methods=["post"], url_path="dispatch")
    def auto_dispatch(self, request):
        result = services.dispatch_queue(user=request.user, mode=AssignmentMode.AUTO, request=request)
        return Response(
            {
                "assigned": [
                    {
                        "public_reference": a.shipment.order.public_reference,
                        "courier_id": a.courier_id,
                        "courier": a.courier.full_name,
                    }
                    for a in result.assigned
                ],
                "waiting": [s.order.public_reference for s in result.waiting],
            }
        )


# --- Espace livreur ---------------------------------------------------------------------------


class CourierSpaceMixin:
    required_capabilities = {"*": COURIER_PANEL}

    def courier(self) -> Courier:
        courier = Courier.objects.select_related("user").filter(user=self.request.user).first()
        if courier is None:
            raise services.PermissionDeniedError(
                "Aucun profil livreur n'est associé à ce compte.", code="not_a_courier"
            )
        return courier


@extend_schema(tags=COURIER_TAGS)
class CourierMeView(CourierSpaceMixin, AdminAPIView):
    @extend_schema(summary="Mon profil livreur", responses=CourierSerializer)
    def get(self, request):
        courier = self.courier()
        return Response(
            CourierSerializer(courier, context={"stats": services.courier_stats([courier.pk])}).data
        )

    @extend_schema(
        summary="Me déclarer en service / hors service",
        request=AvailabilitySerializer,
        responses=CourierSerializer,
    )
    def patch(self, request):
        courier = self.courier()
        serializer = AvailabilitySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        courier = services.set_availability(
            courier=courier, available=serializer.validated_data["is_available"], request=request
        )
        return Response(
            CourierSerializer(courier, context={"stats": services.courier_stats([courier.pk])}).data
        )


@extend_schema(tags=COURIER_TAGS)
class CourierQueueView(CourierSpaceMixin, AdminAPIView):
    @extend_schema(summary="File d'attente de mes zones", responses=OpenApiTypes.OBJECT)
    def get(self, request):
        courier = self.courier()
        if not courier.can_work:
            return Response([])
        shipments = services.courier_queue(courier).prefetch_related(_items_prefetch())
        return Response(_cards(shipments, contact=False))


@extend_schema(tags=COURIER_TAGS)
class CourierDeliveryViewSet(CourierSpaceMixin, AdminViewSet):
    lookup_field = "order_id"
    lookup_value_regex = UUID_REGEX

    @extend_schema(
        summary="Mes livraisons (en cours et 20 dernières terminées)", responses=OpenApiTypes.OBJECT
    )
    def list(self, request):
        courier = self.courier()
        rows = (
            CourierAssignment.objects.current()
            .filter(courier=courier)
            .select_related("shipment__order", "shipment__zone", "shipment__campus_place", "courier__user")
            .prefetch_related(
                Prefetch(
                    "shipment__order__items", queryset=OrderItem.objects.only("id", "order_id", "quantity")
                )
            )
        )
        active = [
            delivery_card(a.shipment, assignment=a)
            for a in rows.filter(completed_at__isnull=True).order_by("assigned_at")
        ]
        done = [
            delivery_card(a.shipment, assignment=a)
            for a in rows.filter(completed_at__isnull=False).order_by("-completed_at")[:20]
        ]
        return Response({"active": active, "done": done})

    def _step(self, request, order_id, step):
        courier = self.courier()
        shipment = _shipment_for_order(order_id)
        serializer = CourierStepSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        assignment = services.courier_step(
            courier=courier, shipment=shipment, step=step, request=request, **serializer.validated_data
        )
        shipment = _shipment_for_order(order_id)
        return Response(delivery_card(shipment, assignment=assignment))

    @extend_schema(summary="Prendre cette commande", request=None, responses=OpenApiTypes.OBJECT)
    @action(detail=True, methods=["post"])
    def claim(self, request, order_id=None):
        courier = self.courier()
        shipment = _shipment_for_order(order_id)
        assignment = services.claim(courier=courier, shipment=shipment, request=request)
        return Response(delivery_card(_shipment_for_order(order_id), assignment=assignment))

    @extend_schema(
        summary="Colis récupéré à la Boutique", request=CourierStepSerializer, responses=OpenApiTypes.OBJECT
    )
    @action(detail=True, methods=["post"])
    def pickup(self, request, order_id=None):
        return self._step(request, order_id, "pickup")

    @extend_schema(
        summary="En route vers le client", request=CourierStepSerializer, responses=OpenApiTypes.OBJECT
    )
    @action(detail=True, methods=["post"])
    def start(self, request, order_id=None):
        return self._step(request, order_id, "start")

    @extend_schema(
        summary="Livrée (code remis par le client)",
        request=CourierStepSerializer,
        responses=OpenApiTypes.OBJECT,
    )
    @action(detail=True, methods=["post"])
    def deliver(self, request, order_id=None):
        return self._step(request, order_id, "deliver")

    @extend_schema(
        summary="Tentative échouée (motif)", request=CourierStepSerializer, responses=OpenApiTypes.OBJECT
    )
    @action(detail=True, methods=["post"])
    def fail(self, request, order_id=None):
        return self._step(request, order_id, "fail")

    @extend_schema(
        summary="Rendre la commande à la file", request=ReasonSerializer, responses=OpenApiTypes.OBJECT
    )
    @action(detail=True, methods=["post"])
    def release(self, request, order_id=None):
        courier = self.courier()
        shipment = _shipment_for_order(order_id)
        services._own_assignment(courier, shipment)
        serializer = ReasonSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.release(
            shipment=shipment, reason=serializer.validated_data["reason"], user=request.user, request=request
        )
        return Response(delivery_card(_shipment_for_order(order_id), contact=False))
