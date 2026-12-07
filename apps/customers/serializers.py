"""Espace client : entrées validées et réponses (contrat attendu par le site Angular et l'app mobile)."""

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from apps.core.media import absolute_media_url
from apps.core.phone import InvalidPhoneNumber, normalize_phone
from apps.orders.choices import CustomerAffiliation, ZoneKind
from apps.orders.models import (
    ROOM_CODE_VALIDATOR,
    CampusPlace,
    DeliveryZone,
    PickupPoint,
    normalize_room_code,
)
from apps.orders.serializers.public import item_image_url

from .models import MAX_ADDRESSES, NOTIFICATION_CHANNELS, AddressKind, Civility

PHONE_HELP = "Ex. 07 00 00 00 00 (Côte d'Ivoire) ou avec l'indicatif du pays : +33 6 12 34 56 78."


def _phone(value: str) -> str:
    try:
        return normalize_phone(value)
    except InvalidPhoneNumber as exc:
        raise serializers.ValidationError(str(exc)) from exc


def _name(value: str) -> str:
    value = " ".join(value.split())
    if len(value) < 2:
        raise serializers.ValidationError("2 caractères au minimum.")
    return value


def _room(value: str) -> str:
    value = normalize_room_code(value)
    if value:
        try:
            ROOM_CODE_VALIDATOR(value)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.messages) from exc
    return value


def _optional_phone(value: str) -> str:
    return _phone(value) if (value or "").strip() else ""


# --- Entrées ----------------------------------------------------------------------------------


class AddressInputSerializer(serializers.Serializer):
    """Adresse précise : chambre ou lieu de remise sur le campus ; ville + quartier + repère en ville."""

    label = serializers.CharField(max_length=40)
    kind = serializers.ChoiceField(choices=AddressKind.choices)
    zone = serializers.PrimaryKeyRelatedField(
        queryset=DeliveryZone.objects.filter(is_active=True), allow_null=True, required=False
    )
    recipient_name = serializers.CharField(max_length=160, required=False, allow_blank=True, default="")
    recipient_phone = serializers.CharField(
        max_length=30, required=False, allow_blank=True, default="", help_text=PHONE_HELP
    )
    room_code = serializers.CharField(max_length=12, required=False, allow_blank=True, default="")
    campus_place = serializers.PrimaryKeyRelatedField(
        queryset=CampusPlace.objects.filter(is_active=True), allow_null=True, required=False
    )
    city = serializers.CharField(max_length=80, required=False, allow_blank=True, default="")
    district = serializers.CharField(max_length=120, required=False, allow_blank=True, default="")
    address_line = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    landmark = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    instructions = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")
    is_default = serializers.BooleanField(required=False, default=False)

    validate_room_code = staticmethod(_room)
    validate_recipient_phone = staticmethod(_optional_phone)

    def validate_label(self, value):
        value = " ".join(value.split())
        if not value:
            raise serializers.ValidationError("Donnez un nom à cette adresse (ex. Maison, Ma chambre).")
        return value

    def validate(self, attrs):
        # Mise à jour partielle : on contrôle l'adresse complète (valeurs actuelles + modifications).
        current = {}
        if self.instance is not None:
            current = {
                name: getattr(self.instance, name)
                for name in (
                    "kind",
                    "zone",
                    "room_code",
                    "campus_place",
                    "city",
                    "district",
                    "address_line",
                    "landmark",
                )
            }
        data = {**current, **attrs} if self.partial else attrs
        kind = data.get("kind")
        errors = {}
        zone = data.get("zone")
        if zone is not None:
            expected = ZoneKind.CAMPUS if kind == AddressKind.CAMPUS else ZoneKind.NATIONAL
            if zone.kind != expected:
                errors["zone"] = ["Cette zone ne correspond pas au type d'adresse."]
        if kind == AddressKind.CAMPUS:
            place = data.get("campus_place")
            if not data.get("room_code") and place is None:
                errors["room_code"] = ["Indiquez votre chambre (ex. G72) ou choisissez un lieu de remise."]
            if place is not None and zone is not None and place.zone_id != zone.pk:
                errors["campus_place"] = ["Ce lieu n'appartient pas à la zone choisie."]
        else:
            if not (data.get("city") or "").strip():
                errors["city"] = ["Indiquez la ville."]
            if not any((data.get(name) or "").strip() for name in ("district", "address_line", "landmark")):
                errors["landmark"] = [
                    "Précisez au moins le quartier, la rue ou un point de repère pour guider le livreur."
                ]
        if errors:
            raise serializers.ValidationError(errors)
        return attrs


class RegisterSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=254)
    password = serializers.CharField(write_only=True, trim_whitespace=False, max_length=128)
    # Facultative pour l'API (anciennes versions de l'app) ; le site et l'app la demandent.
    civility = serializers.ChoiceField(choices=Civility.choices, required=False, allow_blank=True, default="")
    first_name = serializers.CharField(max_length=80)
    last_name = serializers.CharField(max_length=80)
    phone = serializers.CharField(max_length=30, help_text=PHONE_HELP)
    marketing_consent = serializers.BooleanField(required=False, default=False)
    affiliation = serializers.ChoiceField(
        choices=CustomerAffiliation.choices, required=False, default=CustomerAffiliation.EXTERNAL
    )
    student_number = serializers.CharField(required=False, allow_blank=True, max_length=30, default="")
    default_room_code = serializers.CharField(required=False, allow_blank=True, max_length=12, default="")
    addresses = AddressInputSerializer(
        many=True, required=False, default=list, help_text="Facultatif : ajoutables ensuite dans le compte."
    )

    validate_phone = staticmethod(_phone)
    validate_first_name = staticmethod(_name)
    validate_last_name = staticmethod(_name)
    validate_default_room_code = staticmethod(_room)

    def validate_addresses(self, value):
        if len(value) > MAX_ADDRESSES:
            raise serializers.ValidationError(f"{MAX_ADDRESSES} adresses au maximum.")
        return value


class CustomerLoginSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True, trim_whitespace=False)


class CustomerRefreshSerializer(serializers.Serializer):
    refresh = serializers.CharField()


class PasswordResetSerializer(serializers.Serializer):
    email = serializers.EmailField()


class PasswordResetConfirmSerializer(serializers.Serializer):
    uid = serializers.CharField(max_length=64)
    token = serializers.CharField(max_length=128)
    new_password = serializers.CharField(write_only=True, trim_whitespace=False, max_length=128)


class CustomerChangePasswordSerializer(serializers.Serializer):
    current_password = serializers.CharField(write_only=True, trim_whitespace=False)
    new_password = serializers.CharField(write_only=True, trim_whitespace=False, max_length=128)


class DeleteAccountSerializer(serializers.Serializer):
    password = serializers.CharField(write_only=True, trim_whitespace=False)


class NotificationPreferencesSerializer(serializers.Serializer):
    email = serializers.BooleanField(required=False)
    sms = serializers.BooleanField(required=False)
    whatsapp = serializers.BooleanField(required=False)


class CustomerUpdateSerializer(serializers.Serializer):
    civility = serializers.ChoiceField(choices=Civility.choices, required=False)
    first_name = serializers.CharField(max_length=80, required=False)
    last_name = serializers.CharField(max_length=80, required=False)
    phone = serializers.CharField(max_length=30, required=False, help_text=PHONE_HELP)
    default_pickup_point = serializers.PrimaryKeyRelatedField(
        queryset=PickupPoint.objects.filter(is_active=True), allow_null=True, required=False
    )
    marketing_consent = serializers.BooleanField(required=False)
    notification_preferences = NotificationPreferencesSerializer(required=False)
    affiliation = serializers.ChoiceField(choices=CustomerAffiliation.choices, required=False)
    student_number = serializers.CharField(required=False, allow_blank=True, max_length=30)
    default_room_code = serializers.CharField(required=False, allow_blank=True, max_length=12)

    validate_phone = staticmethod(_phone)
    validate_first_name = staticmethod(_name)
    validate_last_name = staticmethod(_name)
    validate_default_room_code = staticmethod(_room)


# --- Réponses ---------------------------------------------------------------------------------


class CustomerSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    email = serializers.EmailField()
    civility = serializers.CharField(source="customer_profile.civility")
    civility_label = serializers.CharField(source="customer_profile.get_civility_display")
    first_name = serializers.CharField()
    last_name = serializers.CharField()
    phone = serializers.CharField()
    default_pickup_point = serializers.IntegerField(
        source="customer_profile.default_pickup_point_id", allow_null=True
    )
    marketing_consent = serializers.BooleanField(source="customer_profile.marketing_consent")
    marketing_consent_at = serializers.DateTimeField(
        source="customer_profile.marketing_consent_at", allow_null=True
    )
    notification_preferences = serializers.SerializerMethodField()
    affiliation = serializers.CharField(source="customer_profile.affiliation")
    affiliation_label = serializers.CharField(source="customer_profile.get_affiliation_display")
    student_number = serializers.CharField(source="customer_profile.student_number")
    default_room_code = serializers.CharField(source="customer_profile.default_room_code")
    date_joined = serializers.DateTimeField()

    def get_notification_preferences(self, user) -> dict:
        prefs = user.customer_profile.notification_preferences or {}
        return {channel: bool(prefs.get(channel)) for channel in NOTIFICATION_CHANNELS}


class CustomerSessionSerializer(serializers.Serializer):
    access = serializers.CharField()
    refresh = serializers.CharField()
    access_expires_in = serializers.IntegerField()
    customer = CustomerSerializer()


class CustomerTokenPairSerializer(serializers.Serializer):
    access = serializers.CharField()
    refresh = serializers.CharField()
    access_expires_in = serializers.IntegerField()


class DetailSerializer(serializers.Serializer):
    detail = serializers.CharField()


class PickupRefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()


class AddressSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    label = serializers.CharField()
    kind = serializers.CharField()
    kind_label = serializers.CharField(source="get_kind_display")
    zone = serializers.IntegerField(source="zone_id", allow_null=True)
    zone_name = serializers.SerializerMethodField()
    recipient_name = serializers.CharField()
    recipient_phone = serializers.CharField()
    room_code = serializers.CharField()
    campus_place = serializers.IntegerField(source="campus_place_id", allow_null=True)
    campus_place_name = serializers.SerializerMethodField()
    city = serializers.CharField()
    district = serializers.CharField()
    address_line = serializers.CharField()
    landmark = serializers.CharField()
    instructions = serializers.CharField()
    is_default = serializers.BooleanField()
    summary = serializers.SerializerMethodField(help_text="Adresse sur une ligne, pour l'affichage.")

    def get_zone_name(self, address) -> str:
        return address.zone.name if address.zone_id else ""

    def get_campus_place_name(self, address) -> str:
        return address.campus_place.name if address.campus_place_id else ""

    def get_summary(self, address) -> str:
        if address.kind == AddressKind.CAMPUS:
            parts = [
                f"Chambre {address.room_code}" if address.room_code else "",
                address.campus_place.name if address.campus_place_id else "",
                "Campus INP-HB",
            ]
        else:
            parts = [address.address_line, address.district, address.city]
        text = ", ".join(part for part in parts if part)
        return f"{text} — {address.landmark}" if address.landmark else text


class OrderItemPreviewSerializer(serializers.Serializer):
    product_name = serializers.CharField()
    product_slug = serializers.SerializerMethodField()
    variant_id = serializers.IntegerField(allow_null=True)
    variant_label = serializers.CharField()
    quantity = serializers.IntegerField()
    image_url = serializers.SerializerMethodField()

    def get_product_slug(self, item) -> str | None:
        product = item.product
        return product.slug if product is not None and product.is_active else None

    def get_image_url(self, item) -> str | None:
        return item_image_url(item, self.context.get("request"))


class CustomerOrderSummarySerializer(serializers.Serializer):
    public_reference = serializers.CharField()
    status = serializers.CharField()
    status_label = serializers.CharField(source="get_status_display")
    payment_status = serializers.CharField()
    payment_status_label = serializers.CharField(source="get_payment_status_display")
    total_xof = serializers.IntegerField()
    items_count = serializers.IntegerField(help_text="Nombre d'unités.")
    items = OrderItemPreviewSerializer(many=True, help_text="Articles commandés, avec leur photo.")
    fulfillment_method = serializers.CharField()
    pickup_point = PickupRefSerializer(allow_null=True)
    created_at = serializers.DateTimeField()


class MonthSerializer(serializers.Serializer):
    month = serializers.CharField(help_text="AAAA-MM")
    orders = serializers.IntegerField()
    total_xof = serializers.IntegerField()


class CategorySpendSerializer(serializers.Serializer):
    name = serializers.CharField()
    quantity = serializers.IntegerField()
    total_xof = serializers.IntegerField()


class ProductPurchaseSerializer(serializers.Serializer):
    product_id = serializers.IntegerField()
    product_slug = serializers.CharField(allow_null=True)
    product_name = serializers.CharField()
    variant_id = serializers.IntegerField()
    variant_label = serializers.CharField()
    image_url = serializers.SerializerMethodField()
    quantity = serializers.IntegerField()
    total_xof = serializers.IntegerField()
    orders_count = serializers.IntegerField()
    last_purchased_at = serializers.DateTimeField()
    still_available = serializers.BooleanField()

    def get_image_url(self, row) -> str | None:
        image = row.get("image")
        if image is None:
            return None
        return absolute_media_url(self.context.get("request"), image.thumbnail or image.image)


class LoyaltySerializer(serializers.Serializer):
    collected_orders = serializers.IntegerField()
    next_reward = serializers.DictField(allow_null=True)


class PurchaseHistorySerializer(serializers.Serializer):
    orders_count = serializers.IntegerField()
    collected_orders_count = serializers.IntegerField()
    cancelled_orders_count = serializers.IntegerField()
    total_ordered_xof = serializers.IntegerField()
    total_collected_xof = serializers.IntegerField()
    savings_xof = serializers.IntegerField()
    average_order_xof = serializers.IntegerField(allow_null=True)
    first_order_at = serializers.DateTimeField(allow_null=True)
    last_order_at = serializers.DateTimeField(allow_null=True)
    monthly = MonthSerializer(many=True)
    categories = CategorySpendSerializer(many=True)
    products = ProductPurchaseSerializer(many=True)
    loyalty = LoyaltySerializer()
    promo_codes_used = serializers.ListField(child=serializers.CharField())
