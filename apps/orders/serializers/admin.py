"""Commandes — API d'administration (/api/v1/admin/orders/).

Le personnel voit les coordonnées et le code de retrait (orders.view) ; les montants restent en
lecture seule (calculés par le serveur, R01) et le statut ne change que par l'action « status ».
"""

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.orders.choices import OrderStatus, ShipmentStatus
from apps.orders.models import Order, OrderItem, OrderStatusHistory
from apps.orders.serializers.public import item_image_url
from apps.orders.services import CANCELLATION_REASON_MAX_LENGTH, STATUS_NOTE_MAX_LENGTH


class AdminPickupPointRefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    code = serializers.CharField()
    name = serializers.CharField()


class AdminBoxRefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    code = serializers.CharField()
    label = serializers.CharField()


class AdminOrderCustomerSerializer(serializers.Serializer):
    first_name = serializers.CharField(source="customer_first_name")
    last_name = serializers.CharField(source="customer_last_name")
    phone = serializers.CharField(source="customer_phone")
    email = serializers.CharField(source="customer_email")
    affiliation = serializers.CharField(source="customer_affiliation")
    affiliation_label = serializers.CharField(source="get_customer_affiliation_display")


class AdminLineSourceSerializer(serializers.Serializer):
    qr_code = serializers.CharField()
    box_code = serializers.CharField()
    box_label = serializers.CharField()


class AdminOrderItemSerializer(serializers.ModelSerializer):
    source = serializers.SerializerMethodField()
    image_url = serializers.SerializerMethodField(help_text="Photo du produit (miniature).")

    class Meta:
        model = OrderItem
        fields = [
            "id",
            "product_id",
            "variant_id",
            "product_name",
            "product_reference",
            "variant_label",
            "sku",
            "unit_price_xof",
            "quantity",
            "line_total_xof",
            "image_url",
            "source",
        ]
        read_only_fields = fields

    def get_image_url(self, item) -> str | None:
        return item_image_url(item, self.context.get("request"))

    @extend_schema_field(AdminLineSourceSerializer(allow_null=True))
    def get_source(self, item):
        if not item.source_qr_id:
            return None
        box = item.source_box
        return {
            "qr_code": item.source_qr.code,
            "box_code": box.code if box else "",
            "box_label": box.label if box else "",
        }


class AdminStatusHistorySerializer(serializers.ModelSerializer):
    from_status = serializers.SerializerMethodField()
    from_status_label = serializers.SerializerMethodField()
    to_status_label = serializers.CharField(source="get_to_status_display")
    changed_by = serializers.SerializerMethodField()

    class Meta:
        model = OrderStatusHistory
        fields = [
            "from_status",
            "from_status_label",
            "to_status",
            "to_status_label",
            "changed_by",
            "note",
            "created_at",
        ]
        read_only_fields = fields

    def get_from_status(self, entry) -> str | None:
        return entry.from_status or None

    def get_from_status_label(self, entry) -> str | None:
        return entry.get_from_status_display() if entry.from_status else None

    def get_changed_by(self, entry) -> str | None:
        """E-mail du membre du personnel ; vide : client ou système."""
        return entry.changed_by.email if entry.changed_by_id else None


class AdminOrderListSerializer(serializers.ModelSerializer):
    status_label = serializers.CharField(source="get_status_display")
    payment_status_label = serializers.CharField(source="get_payment_status_display")
    payment_method_label = serializers.CharField(source="get_payment_method_display")
    fulfillment_method_label = serializers.CharField(source="get_fulfillment_method_display")
    customer = AdminOrderCustomerSerializer(source="*")
    pickup_point = AdminPickupPointRefSerializer(allow_null=True)
    source_box = AdminBoxRefSerializer(allow_null=True)
    items_count = serializers.IntegerField(help_text="Nombre d'unités commandées.")
    items_preview = serializers.SerializerMethodField(
        help_text="Articles (photo, nom, quantité) pour la liste."
    )

    class Meta:
        model = Order
        fields = [
            "id",
            "public_reference",
            "status",
            "status_label",
            "payment_status",
            "payment_status_label",
            "payment_method",
            "payment_method_label",
            "fulfillment_method",
            "fulfillment_method_label",
            "channel",
            "customer",
            "customer_first_name",
            "customer_last_name",
            "customer_phone",
            "customer_email",
            "pickup_point",
            "pickup_code",
            "subtotal_xof",
            "discount_xof",
            "shipping_fee_xof",
            "total_xof",
            "currency",
            "items_count",
            "items_preview",
            "source_box",
            "created_at",
            "ready_at",
            "collected_at",
            "cancelled_at",
        ]
        read_only_fields = fields

    def get_items_preview(self, order) -> list[dict]:
        request = self.context.get("request")
        return [
            {
                "product_name": item.product_name,
                "variant_label": item.variant_label,
                "quantity": item.quantity,
                "image_url": item_image_url(item, request),
            }
            for item in order.items.all()
        ]


class AdminShipmentEventSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    status = serializers.CharField()
    status_label = serializers.CharField(source="get_status_display")
    occurred_at = serializers.DateTimeField()
    location = serializers.CharField()
    note = serializers.CharField()
    source = serializers.CharField()
    created_by = serializers.EmailField(source="created_by.email", default=None)


class AdminShipmentSerializer(serializers.Serializer):
    status = serializers.CharField()
    status_label = serializers.CharField(source="get_status_display")
    zone = serializers.SerializerMethodField()
    recipient_name = serializers.CharField()
    recipient_phone = serializers.CharField()
    city = serializers.CharField()
    district = serializers.CharField()
    address_line = serializers.CharField()
    landmark = serializers.CharField()
    instructions = serializers.CharField()
    room_code = serializers.CharField()
    campus_place = serializers.CharField(source="campus_place.name", default="")
    latitude = serializers.DecimalField(max_digits=9, decimal_places=6, allow_null=True)
    longitude = serializers.DecimalField(max_digits=9, decimal_places=6, allow_null=True)
    carrier = serializers.CharField()
    tracking_number = serializers.CharField()
    tracking_url = serializers.CharField()
    courier_name = serializers.CharField()
    courier_phone = serializers.CharField()
    fee_xof = serializers.IntegerField()
    estimated_delivery_date = serializers.DateField(allow_null=True)
    shipped_at = serializers.DateTimeField(allow_null=True)
    delivered_at = serializers.DateTimeField(allow_null=True)
    delivery_attempts = serializers.IntegerField()
    received_by = serializers.CharField()
    events = AdminShipmentEventSerializer(many=True, source="events.all")

    def get_zone(self, shipment) -> dict | None:
        zone = shipment.zone
        return {"id": zone.pk, "code": zone.code, "name": zone.name, "kind": zone.kind} if zone else None


class AdminOrderDetailSerializer(AdminOrderListSerializer):
    items = AdminOrderItemSerializer(many=True)
    status_history = AdminStatusHistorySerializer(many=True)
    pickup_qr_payload = serializers.SerializerMethodField()
    allowed_transitions = serializers.SerializerMethodField()
    shipment = serializers.SerializerMethodField()
    collected_by = serializers.SerializerMethodField()
    cancelled_by = serializers.SerializerMethodField()

    class Meta(AdminOrderListSerializer.Meta):
        fields = [
            *AdminOrderListSerializer.Meta.fields,
            "items",
            "status_history",
            "allowed_transitions",
            "pickup_qr_payload",
            "shipment",
            "shipped_at",
            "delivered_at",
            "customer_note",
            "internal_note",
            "cancellation_reason",
            "collected_by",
            "cancelled_by",
            "accepted_terms_at",
        ]
        read_only_fields = fields

    @extend_schema_field(AdminShipmentSerializer(allow_null=True))
    def get_shipment(self, order):
        shipment = getattr(order, "shipment", None)
        return AdminShipmentSerializer(shipment).data if shipment else None

    def get_pickup_qr_payload(self, order) -> str:
        return f"INPHB-PICKUP:{order.public_reference}:{order.pickup_code}"

    def get_allowed_transitions(self, order) -> list[str]:
        from apps.orders.services import allowed_transitions

        allowed = allowed_transitions(order)
        return [status for status in OrderStatus.values if status in allowed]

    def get_collected_by(self, order) -> str | None:
        return order.collected_by.email if order.collected_by_id else None

    def get_cancelled_by(self, order) -> str | None:
        return order.cancelled_by.email if order.cancelled_by_id else None


# --- Entrées -------------------------------------------------------------------------------


class OrderStatusChangeSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=OrderStatus.choices)
    note = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=STATUS_NOTE_MAX_LENGTH
    )
    reason = serializers.CharField(
        required=False,
        allow_blank=True,
        default="",
        max_length=CANCELLATION_REASON_MAX_LENGTH,
        help_text="Obligatoire pour une annulation.",
    )
    pickup_code = serializers.CharField(
        required=False,
        allow_blank=True,
        default="",
        max_length=20,
        help_text="Obligatoire pour « Retirée » : code présenté par le client.",
    )

    def validate(self, attrs):
        if attrs["status"] == OrderStatus.CANCELLED and not attrs["reason"].strip():
            raise serializers.ValidationError({"reason": ["Le motif d'annulation est obligatoire."]})
        if attrs["status"] == OrderStatus.COLLECTED and not attrs["pickup_code"].strip():
            raise serializers.ValidationError(
                {"pickup_code": ["Le code de retrait est obligatoire pour cette transition."]}
            )
        return attrs


class PickupLookupSerializer(serializers.Serializer):
    code = serializers.CharField(required=False, allow_blank=True, max_length=20)
    payload = serializers.CharField(
        required=False,
        allow_blank=True,
        max_length=80,
        help_text="Contenu du QR de retrait (INPHB-PICKUP:…).",
    )

    def validate(self, attrs):
        if not (attrs.get("code", "").strip() or attrs.get("payload", "").strip()):
            raise serializers.ValidationError({"code": ["Saisissez le code de retrait ou scannez le QR."]})
        return attrs


class VerifyPickupSerializer(serializers.Serializer):
    pickup_code = serializers.CharField(max_length=20)


class InternalNoteSerializer(serializers.Serializer):
    internal_note = serializers.CharField(allow_blank=True, max_length=2000)


class ShipmentUpdateSerializer(serializers.Serializer):
    carrier = serializers.CharField(required=False, allow_blank=True, max_length=80)
    tracking_number = serializers.CharField(required=False, allow_blank=True, max_length=80)
    tracking_url = serializers.URLField(required=False, allow_blank=True)
    courier_name = serializers.CharField(required=False, allow_blank=True, max_length=120)
    courier_phone = serializers.CharField(required=False, allow_blank=True, max_length=30)
    estimated_delivery_date = serializers.DateField(required=False, allow_null=True)
    recipient_name = serializers.CharField(required=False, max_length=160)
    recipient_phone = serializers.CharField(required=False, max_length=30)
    city = serializers.CharField(required=False, max_length=80)
    district = serializers.CharField(required=False, allow_blank=True, max_length=120)
    address_line = serializers.CharField(required=False, allow_blank=True, max_length=255)
    landmark = serializers.CharField(required=False, allow_blank=True, max_length=255)
    instructions = serializers.CharField(required=False, allow_blank=True, max_length=500)
    latitude = serializers.DecimalField(max_digits=9, decimal_places=6, required=False, allow_null=True)
    longitude = serializers.DecimalField(max_digits=9, decimal_places=6, required=False, allow_null=True)


class ShipmentEventCreateSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=[c for c in ShipmentStatus.choices if c[0] != "pending"])
    occurred_at = serializers.DateTimeField(required=False, help_text="Par défaut : maintenant.")
    location = serializers.CharField(required=False, allow_blank=True, max_length=160, default="")
    note = serializers.CharField(required=False, allow_blank=True, max_length=255, default="")
    reason = serializers.CharField(
        required=False, allow_blank=True, max_length=255, default="", help_text="Retour ou annulation."
    )
    received_by = serializers.CharField(
        required=False,
        allow_blank=True,
        max_length=160,
        default="",
        help_text="Livrée : qui a reçu le colis.",
    )
