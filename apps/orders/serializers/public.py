"""Panier, commande et suivi publics (contrat G.4)."""

from django.conf import settings
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.catalog.choices import Availability
from apps.catalog.serializers.public import product_thumbnail_url
from apps.core.phone import InvalidPhoneNumber, normalize_phone
from apps.orders.choices import CustomerAffiliation, FulfillmentMethod, PaymentMethod, ShipmentStatus
from apps.orders.models import (
    CUSTOMER_NOTE_MAX_LENGTH,
    ROOM_CODE_VALIDATOR,
    PickupPoint,
    normalize_room_code,
)
from apps.orders.services import PAYMENT_DISABLED_MESSAGE


class PickupPointSerializer(serializers.ModelSerializer):
    class Meta:
        model = PickupPoint
        fields = ["id", "code", "name", "address", "instructions", "opening_hours", "phone"]
        read_only_fields = fields


# --- Entrées -------------------------------------------------------------------------------


class CartItemSerializer(serializers.Serializer):
    variant_id = serializers.IntegerField(min_value=1)
    quantity = serializers.IntegerField(min_value=1, max_value=1000)
    source_qr_code = serializers.CharField(
        required=False,
        allow_blank=True,
        allow_null=True,
        max_length=40,
        help_text="Code du QR scanné (objet attribution de la résolution).",
    )
    expected_unit_price_xof = serializers.IntegerField(
        required=False,
        allow_null=True,
        min_value=0,
        help_text="Prix affiché au client : s'il diffère, problème non bloquant price_changed.",
    )


class CartValidateSerializer(serializers.Serializer):
    items = CartItemSerializer(many=True, allow_empty=False, max_length=settings.MAX_LINES_PER_ORDER * 2)


class CustomerSerializer(serializers.Serializer):
    first_name = serializers.CharField(min_length=2, max_length=80)
    last_name = serializers.CharField(min_length=2, max_length=80)
    phone = serializers.CharField(max_length=30, help_text="Ex. 07 00 00 00 00 ou +225 07 00 00 00 00.")
    email = serializers.EmailField(required=False, allow_blank=True, default="")
    affiliation = serializers.ChoiceField(
        choices=CustomerAffiliation.choices,
        required=False,
        allow_blank=True,
        default="",
        help_text="Étudiant, personnel INP-HB ou externe (campus réservé aux internes).",
    )

    def validate_phone(self, value):
        try:
            return normalize_phone(value)
        except InvalidPhoneNumber as exc:
            raise serializers.ValidationError(str(exc)) from exc

    def validate_email(self, value):
        return value.strip().lower()


class OrderLineSerializer(serializers.Serializer):
    """Aucun prix n'est accepté : le serveur seul fixe les montants (R01). Tout champ en trop est ignoré."""

    variant_id = serializers.IntegerField(min_value=1)
    quantity = serializers.IntegerField(min_value=1, max_value=1000)
    source_qr_code = serializers.CharField(required=False, allow_blank=True, allow_null=True, max_length=40)


class DeliveryAddressSerializer(serializers.Serializer):
    """Adresse de livraison (Phase 2). Frais : ceux de la zone, calculés par le serveur."""

    zone_id = serializers.IntegerField(min_value=1)
    recipient_name = serializers.CharField(required=False, allow_blank=True, max_length=160, default="")
    recipient_phone = serializers.CharField(required=False, allow_blank=True, max_length=30, default="")
    city = serializers.CharField(
        required=False, allow_blank=True, max_length=80, default="", help_text="Facultatif sur le campus."
    )
    room_code = serializers.CharField(
        required=False, allow_blank=True, max_length=12, default="", help_text="Campus : chambre, ex. G72."
    )
    campus_place_id = serializers.IntegerField(
        required=False, allow_null=True, min_value=1, help_text="Campus : lieu de remise (app/config)."
    )
    district = serializers.CharField(required=False, allow_blank=True, max_length=120, default="")
    address_line = serializers.CharField(required=False, allow_blank=True, max_length=255, default="")
    landmark = serializers.CharField(
        required=False,
        allow_blank=True,
        max_length=255,
        default="",
        help_text="Point de repère (ex. « derrière la pharmacie du Lac »).",
    )
    instructions = serializers.CharField(required=False, allow_blank=True, max_length=500, default="")
    latitude = serializers.DecimalField(
        max_digits=9, decimal_places=6, required=False, allow_null=True, min_value=-90, max_value=90
    )
    longitude = serializers.DecimalField(
        max_digits=9, decimal_places=6, required=False, allow_null=True, min_value=-180, max_value=180
    )

    def validate_recipient_phone(self, value):
        if not value:
            return value
        try:
            return normalize_phone(value)
        except InvalidPhoneNumber as exc:
            raise serializers.ValidationError(str(exc)) from exc

    def validate_room_code(self, value):
        value = normalize_room_code(value)
        if value:
            ROOM_CODE_VALIDATOR(value)
        return value


class OrderCreateSerializer(serializers.Serializer):
    customer = CustomerSerializer()
    fulfillment_method = serializers.ChoiceField(
        choices=FulfillmentMethod.choices,
        default=FulfillmentMethod.CLICK_AND_COLLECT,
        help_text="« delivery » : refusé (delivery_unavailable) tant que la livraison n'est pas ouverte.",
    )
    pickup_point_id = serializers.IntegerField(
        min_value=1, required=False, help_text="Obligatoire pour le retrait en boutique."
    )
    delivery = DeliveryAddressSerializer(required=False, help_text="Obligatoire pour une livraison.")
    payment_method = serializers.ChoiceField(
        choices=PaymentMethod.choices,
        required=False,
        default="",
        allow_blank=True,
        help_text="Moyen de paiement choisi (Mobile Money ou au retrait). Aucun débit n'est déclenché.",
    )
    items = OrderLineSerializer(many=True, allow_empty=False, max_length=settings.MAX_LINES_PER_ORDER)
    customer_note = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=CUSTOMER_NOTE_MAX_LENGTH
    )
    accept_terms = serializers.BooleanField(
        required=False, default=False, help_text="Obligatoire dès qu'une page CGV est publiée (Phase 2)."
    )

    def validate(self, attrs):
        attrs["customer_note"] = attrs.get("customer_note", "").strip()
        if attrs["fulfillment_method"] == FulfillmentMethod.CLICK_AND_COLLECT and not attrs.get(
            "pickup_point_id"
        ):
            raise serializers.ValidationError({"pickup_point_id": ["Choisissez un point de retrait."]})
        return attrs


class OrderLookupSerializer(serializers.Serializer):
    public_reference = serializers.CharField(max_length=20)
    phone = serializers.CharField(max_length=30)


# --- Réponses ------------------------------------------------------------------------------


class CartIssueSerializer(serializers.Serializer):
    code = serializers.ChoiceField(
        choices=[
            "out_of_stock",
            "insufficient_stock",
            "product_unavailable",
            "quantity_limit_exceeded",
            "price_changed",
        ]
    )
    message = serializers.CharField()


class CartLineResultSerializer(serializers.Serializer):
    variant_id = serializers.IntegerField()
    product_name = serializers.CharField(allow_null=True)
    variant_label = serializers.CharField(allow_null=True)
    unit_price_xof = serializers.IntegerField(allow_null=True)
    quantity = serializers.IntegerField()
    line_total_xof = serializers.IntegerField()
    availability = serializers.ChoiceField(choices=Availability.choices, allow_null=True)
    max_orderable_quantity = serializers.IntegerField()
    attribution_applied = serializers.BooleanField()
    issues = CartIssueSerializer(many=True)


class CartResultSerializer(serializers.Serializer):
    items = CartLineResultSerializer(many=True)
    subtotal_xof = serializers.IntegerField()
    discount_xof = serializers.IntegerField()
    fees_xof = serializers.IntegerField()
    total_xof = serializers.IntegerField()
    currency = serializers.CharField()
    is_valid = serializers.BooleanField(
        help_text="Aucun problème bloquant (price_changed n'est pas bloquant)."
    )
    maintenance_mode = serializers.BooleanField()


class OrderPickupPointSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    address = serializers.CharField()
    opening_hours = serializers.CharField()


def item_image_url(item, request=None) -> str | None:
    """Photo principale (miniature) du produit commandé ; None si le produit n'a pas de photo."""
    return product_thumbnail_url(item.product, request)  # préchargées : items__product__images


class LineSourceSerializer(serializers.Serializer):
    qr_code = serializers.CharField()
    box_code = serializers.CharField()


class OrderLineResultSerializer(serializers.Serializer):
    product_name = serializers.CharField()
    product_slug = serializers.SerializerMethodField(help_text="null si le produit n'est plus en vente.")
    variant_id = serializers.IntegerField(allow_null=True)
    variant_label = serializers.CharField()
    sku = serializers.CharField()
    unit_price_xof = serializers.IntegerField()
    quantity = serializers.IntegerField()
    line_total_xof = serializers.IntegerField()
    image_url = serializers.SerializerMethodField(help_text="Photo du produit (miniature).")
    source = serializers.SerializerMethodField()

    def get_product_slug(self, item) -> str | None:
        product = item.product
        return product.slug if product is not None and product.is_active else None

    def get_image_url(self, item) -> str | None:
        return item_image_url(item, self.context.get("request"))

    @extend_schema_field(LineSourceSerializer(allow_null=True))
    def get_source(self, item):
        if not item.source_qr_id:
            return None
        return {"qr_code": item.source_qr.code, "box_code": item.source_box.code if item.source_box else ""}


class ShipmentEventPublicSerializer(serializers.Serializer):
    status = serializers.CharField()
    status_label = serializers.CharField(source="get_status_display")
    occurred_at = serializers.DateTimeField()
    location = serializers.CharField()


class ShipmentPublicSerializer(serializers.Serializer):
    """Suivi de livraison visible avec la seule référence : ni adresse ni téléphone."""

    status = serializers.ChoiceField(choices=ShipmentStatus.choices)
    status_label = serializers.CharField(source="get_status_display")
    zone = serializers.CharField(source="zone.name", default=None)
    city = serializers.CharField()
    carrier = serializers.CharField()
    tracking_number = serializers.CharField()
    tracking_url = serializers.CharField()
    estimated_delivery_date = serializers.DateField(allow_null=True)
    shipped_at = serializers.DateTimeField(allow_null=True)
    delivered_at = serializers.DateTimeField(allow_null=True)
    delivery_attempts = serializers.IntegerField()
    events = ShipmentEventPublicSerializer(many=True, source="events.all")


class ShipmentDetailSerializer(ShipmentPublicSerializer):
    """Avec la référence ET le téléphone (ou le compte client) : adresse et contact du livreur."""

    recipient_name = serializers.CharField()
    recipient_phone = serializers.CharField()
    district = serializers.CharField()
    address_line = serializers.CharField()
    landmark = serializers.CharField()
    instructions = serializers.CharField()
    room_code = serializers.CharField()
    campus_place = serializers.CharField(source="campus_place.name", default="")
    courier_name = serializers.CharField()
    courier_phone = serializers.CharField()
    fee_xof = serializers.IntegerField()
    received_by = serializers.CharField()


def _shipment_or_none(order):
    return (
        getattr(order, "shipment", None) if order.fulfillment_method == FulfillmentMethod.DELIVERY else None
    )


class OrderSummarySerializer(serializers.Serializer):
    """Suivi public (GET /orders/{référence}/) : ni coordonnées ni code de retrait."""

    public_reference = serializers.CharField()
    status = serializers.CharField()
    status_label = serializers.CharField()
    payment_status = serializers.CharField()
    payment_status_label = serializers.CharField()
    payment_method = serializers.CharField()
    payment_method_label = serializers.CharField(source="get_payment_method_display")
    fulfillment_method = serializers.CharField()
    fulfillment_method_label = serializers.CharField(source="get_fulfillment_method_display")
    pickup_point = OrderPickupPointSerializer(allow_null=True)
    delivery = serializers.SerializerMethodField()
    customer_name = serializers.CharField(source="masked_name", help_text="Nom masqué : « A. K. ».")
    items = OrderLineResultSerializer(many=True, source="items.all")
    subtotal_xof = serializers.IntegerField()
    discount_xof = serializers.IntegerField()
    shipping_fee_xof = serializers.IntegerField()
    total_xof = serializers.IntegerField()
    currency = serializers.CharField()
    created_at = serializers.DateTimeField()
    ready_at = serializers.DateTimeField(allow_null=True)
    collected_at = serializers.DateTimeField(allow_null=True)
    shipped_at = serializers.DateTimeField(allow_null=True)
    delivered_at = serializers.DateTimeField(allow_null=True)
    cancelled_at = serializers.DateTimeField(allow_null=True)

    delivery_serializer = ShipmentPublicSerializer

    @extend_schema_field(ShipmentPublicSerializer(allow_null=True))
    def get_delivery(self, order):
        shipment = _shipment_or_none(order)
        return self.delivery_serializer(shipment).data if shipment else None


class OrderCustomerSerializer(serializers.Serializer):
    first_name = serializers.CharField(source="customer_first_name")
    last_name = serializers.CharField(source="customer_last_name")
    phone = serializers.CharField(source="customer_phone")
    email = serializers.CharField(source="customer_email")


class OrderDetailSerializer(OrderSummarySerializer):
    """Commande créée ou retrouvée (référence + téléphone) : code de retrait et coordonnées."""

    customer_name = None
    delivery_serializer = ShipmentDetailSerializer
    payment_message = serializers.SerializerMethodField()
    pickup_code = serializers.CharField()
    pickup_qr_payload = serializers.SerializerMethodField(help_text="Contenu du QR de retrait à présenter.")
    customer = OrderCustomerSerializer(source="*")
    customer_note = serializers.CharField()

    def get_payment_message(self, order) -> str:
        return "" if order.payment_status == "paid" else PAYMENT_DISABLED_MESSAGE

    def get_pickup_qr_payload(self, order) -> str:
        return f"INPHB-PICKUP:{order.public_reference}:{order.pickup_code}"


class OrderWarningSerializer(serializers.Serializer):
    code = serializers.CharField()
    source_qr_code = serializers.CharField()
    variant_id = serializers.IntegerField()


class OrderCreatedSerializer(OrderDetailSerializer):
    warnings = OrderWarningSerializer(many=True)
