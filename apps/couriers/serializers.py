"""Livreurs, file d'attente et tableau de bord des livraisons (contrat de l'admin Angular)."""

from django.utils import timezone
from rest_framework import serializers

from apps.catalog.serializers.public import product_thumbnail_url
from apps.core.models import SiteSettings
from apps.core.phone import InvalidPhoneNumber, normalize_phone
from apps.orders.models import CampusPlace, DeliveryZone, Shipment

from .models import Courier, CourierAssignment, CourierKind, CourierProfileType, Vehicle


def _phone(value: str) -> str:
    try:
        return normalize_phone(value)
    except InvalidPhoneNumber as exc:
        raise serializers.ValidationError(str(exc)) from exc


# --- Réglages, zones, lieux ---------------------------------------------------------------------


class DeliverySettingsSerializer(serializers.ModelSerializer):
    class Meta:
        model = SiteSettings
        fields = [
            "delivery_enabled",
            "campus_delivery_enabled",
            "national_delivery_enabled",
            "auto_dispatch_enabled",
        ]


class CampusPlaceSerializer(serializers.ModelSerializer):
    class Meta:
        model = CampusPlace
        fields = ["id", "zone", "name", "description", "is_active", "position"]

    def validate_zone(self, zone):
        if zone.kind != "campus":
            raise serializers.ValidationError("Les lieux de remise appartiennent à une zone du campus.")
        return zone


class DeliveryZoneSerializer(serializers.ModelSerializer):
    kind_label = serializers.CharField(source="get_kind_display", read_only=True)
    places = CampusPlaceSerializer(many=True, read_only=True)
    couriers_count = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = DeliveryZone
        fields = [
            "id",
            "code",
            "name",
            "kind",
            "kind_label",
            "description",
            "fee_xof",
            "min_days",
            "max_days",
            "is_active",
            "position",
            "places",
            "couriers_count",
        ]

    def validate(self, attrs):
        min_days = attrs.get("min_days", getattr(self.instance, "min_days", 1))
        max_days = attrs.get("max_days", getattr(self.instance, "max_days", 1))
        if max_days < min_days:
            raise serializers.ValidationError({"max_days": ["Le délai maximal précède le délai minimal."]})
        return attrs


# --- Livreurs ---------------------------------------------------------------------------------


class ZoneRefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    kind = serializers.CharField()


class CourierSerializer(serializers.ModelSerializer):
    email = serializers.EmailField(source="user.email", read_only=True)
    first_name = serializers.CharField(source="user.first_name", read_only=True)
    last_name = serializers.CharField(source="user.last_name", read_only=True)
    full_name = serializers.CharField(read_only=True)
    kind_label = serializers.CharField(source="get_kind_display", read_only=True)
    profile_type_label = serializers.CharField(source="get_profile_type_display", read_only=True)
    vehicle_label = serializers.CharField(source="get_vehicle_display", read_only=True)
    zones = ZoneRefSerializer(many=True, read_only=True)
    period_state = serializers.CharField(read_only=True)
    can_work = serializers.BooleanField(read_only=True)
    account_active = serializers.BooleanField(source="user.is_active", read_only=True)
    must_change_password = serializers.BooleanField(source="user.must_change_password", read_only=True)
    last_login = serializers.DateTimeField(source="user.last_login", read_only=True, allow_null=True)
    open_deliveries = serializers.SerializerMethodField()
    delivered_today = serializers.SerializerMethodField()
    delivered_total = serializers.SerializerMethodField()

    class Meta:
        model = Courier
        fields = [
            "id",
            "email",
            "first_name",
            "last_name",
            "full_name",
            "kind",
            "kind_label",
            "profile_type",
            "profile_type_label",
            "company_name",
            "student_number",
            "phone",
            "vehicle",
            "vehicle_label",
            "zones",
            "max_active_deliveries",
            "is_active",
            "is_available",
            "available_since",
            "active_from",
            "active_until",
            "period_state",
            "can_work",
            "account_active",
            "must_change_password",
            "last_login",
            "notes",
            "open_deliveries",
            "delivered_today",
            "delivered_total",
            "created_at",
        ]

    def _stats(self, courier) -> dict:
        return (self.context.get("stats") or {}).get(courier.pk, {})

    def get_open_deliveries(self, courier) -> int:
        return self._stats(courier).get("open", 0)

    def get_delivered_today(self, courier) -> int:
        return self._stats(courier).get("delivered_today", 0)

    def get_delivered_total(self, courier) -> int:
        return self._stats(courier).get("delivered_total", 0)


class CourierWriteSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=254)
    first_name = serializers.CharField(max_length=80)
    last_name = serializers.CharField(max_length=80)
    phone = serializers.CharField(max_length=30)
    kind = serializers.ChoiceField(choices=CourierKind.choices)
    profile_type = serializers.ChoiceField(choices=CourierProfileType.choices)
    company_name = serializers.CharField(max_length=120, required=False, allow_blank=True, default="")
    student_number = serializers.CharField(max_length=30, required=False, allow_blank=True, default="")
    vehicle = serializers.ChoiceField(choices=Vehicle.choices)
    zones = serializers.PrimaryKeyRelatedField(
        queryset=DeliveryZone.objects.all(), many=True, required=False, default=list
    )
    max_active_deliveries = serializers.IntegerField(min_value=1, max_value=20, required=False, default=3)
    is_active = serializers.BooleanField(required=False, default=True)
    active_from = serializers.DateField(required=False, allow_null=True, default=None)
    active_until = serializers.DateField(required=False, allow_null=True, default=None)
    notes = serializers.CharField(required=False, allow_blank=True, default="")

    validate_phone = staticmethod(_phone)

    def validate(self, attrs):
        start, end = attrs.get("active_from"), attrs.get("active_until")
        if start and end and end < start:
            raise serializers.ValidationError({"active_until": ["La fin de mission précède son début."]})
        if attrs.get("kind") == CourierKind.EXTERNAL and not end and not self.partial:
            raise serializers.ValidationError(
                {
                    "active_until": [
                        "Un livreur externe est actif sur une période : indiquez sa fin de mission."
                    ]
                }
            )
        return attrs


class CourierUpdateSerializer(CourierWriteSerializer):
    """Le type (interne / externe) et l'e-mail ne changent pas : on crée un autre profil."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("email", "kind"):
            self.fields.pop(name)
        for item in self.fields.values():
            item.required = False
            if hasattr(item, "default"):
                item.default = serializers.empty


class AvailabilitySerializer(serializers.Serializer):
    is_available = serializers.BooleanField()


class AssignSerializer(serializers.Serializer):
    courier_id = serializers.PrimaryKeyRelatedField(queryset=Courier.objects.all(), source="courier")
    force = serializers.BooleanField(required=False, default=False)
    reason = serializers.CharField(required=False, allow_blank=True, max_length=255, default="")


class ReasonSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=255)


class CourierStepSerializer(serializers.Serializer):
    note = serializers.CharField(required=False, allow_blank=True, max_length=255, default="")
    code = serializers.CharField(required=False, allow_blank=True, max_length=12, default="")
    received_by = serializers.CharField(required=False, allow_blank=True, max_length=160, default="")


# --- Cartes de livraison (file, tournées, tableau de bord) -------------------------------------


def courier_ref(courier: Courier | None) -> dict | None:
    if courier is None:
        return None
    return {
        "id": courier.pk,
        "full_name": courier.full_name,
        "phone": courier.phone,
        "kind": courier.kind,
        "vehicle_label": courier.get_vehicle_display(),
    }


def delivery_card(
    shipment: Shipment, *, assignment: CourierAssignment | None = None, contact: bool = True
) -> dict:
    """Une livraison telle que la voient l'administration et le livreur.

    contact=False (file d'attente vue par un livreur) : ni nom complet ni téléphone du client tant
    qu'il n'a pas pris la commande.
    """
    order = shipment.order
    now = timezone.now()
    ready_at = order.ready_at
    items = getattr(order, "items_count", None)
    if items is None:
        items = sum(item.quantity for item in order.items.all())
    card = {
        "order_id": str(order.pk),
        "public_reference": order.public_reference,
        "order_status": order.status,
        "order_status_label": order.get_status_display(),
        "shipment_status": shipment.status,
        "shipment_status_label": shipment.get_status_display(),
        "zone": {"id": shipment.zone_id, "name": shipment.zone.name, "kind": shipment.zone.kind}
        if shipment.zone
        else None,
        "city": shipment.city,
        "district": shipment.district,
        "room_code": shipment.room_code,
        "campus_place": shipment.campus_place.name if shipment.campus_place else "",
        "landmark": shipment.landmark,
        "items_count": items,
        "items": [
            {
                "product_name": item.product_name,
                "variant_label": item.variant_label,
                "quantity": item.quantity,
                "image_url": product_thumbnail_url(item.product),
            }
            for item in order.items.all()
        ],
        "total_xof": order.total_xof,
        "fee_xof": shipment.fee_xof,
        "payment_status": order.payment_status,
        "payment_method_label": (
            "Paiement à la livraison"
            if order.payment_method == "on_pickup"
            else order.get_payment_method_display()
        )
        if order.payment_method
        else "",
        "customer_affiliation_label": order.get_customer_affiliation_display()
        if order.customer_affiliation
        else "",
        "ready_at": ready_at,
        "waiting_minutes": int((now - ready_at).total_seconds() // 60) if ready_at else None,
        "estimated_delivery_date": shipment.estimated_delivery_date,
        "delivery_attempts": shipment.delivery_attempts,
        "courier": None,
        "assignment": None,
    }
    if contact:
        card.update(
            {
                "recipient_name": shipment.recipient_name,
                "recipient_phone": shipment.recipient_phone,
                "address_line": shipment.address_line,
                "instructions": shipment.instructions,
            }
        )
    else:
        card["recipient_name"] = order.masked_name
    if assignment is not None:
        card["courier"] = courier_ref(assignment.courier)
        card["assignment"] = {
            "mode": assignment.mode,
            "mode_label": assignment.get_mode_display(),
            "assigned_at": assignment.assigned_at,
            "picked_up_at": assignment.picked_up_at,
            "completed_at": assignment.completed_at,
            "score": assignment.score,
        }
    return card


def candidate_dict(candidate) -> dict:
    return {
        "courier": courier_ref(candidate.courier),
        "score": candidate.score,
        "load": candidate.load,
        "max_active_deliveries": candidate.courier.max_active_deliveries,
        "reasons": candidate.reasons,
    }
