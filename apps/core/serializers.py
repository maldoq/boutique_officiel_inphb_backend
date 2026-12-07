"""Forme JSON des routes système (contrat partagé avec Angular et Flutter)."""

from rest_framework import serializers


class HealthSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=["ok", "degraded"])
    database = serializers.ChoiceField(choices=["ok", "error"])
    version = serializers.CharField()
    time = serializers.DateTimeField()


class ShopSerializer(serializers.Serializer):
    name = serializers.CharField()
    slogan = serializers.CharField()
    contact_phone = serializers.CharField(allow_blank=True)
    contact_email = serializers.CharField(allow_blank=True)


class MobileVersionSerializer(serializers.Serializer):
    min_supported_version = serializers.CharField()
    latest_version = serializers.CharField()


class FeaturesSerializer(serializers.Serializer):
    guest_checkout = serializers.BooleanField()
    online_payment = serializers.BooleanField()
    customer_accounts = serializers.BooleanField()
    delivery = serializers.BooleanField()
    promo_codes = serializers.BooleanField()
    reviews = serializers.BooleanField(help_text="Avis clients : lecture pour tous, écriture avec un compte.")
    reviews_premoderation = serializers.BooleanField(
        help_text="Avis publiés après validation de la Boutique."
    )


class CampusPlaceSummarySerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    description = serializers.CharField(allow_blank=True)


class DeliveryZoneSummarySerializer(serializers.Serializer):
    id = serializers.IntegerField()
    code = serializers.CharField()
    name = serializers.CharField()
    kind = serializers.ChoiceField(
        choices=["campus", "national"], help_text="campus : livreurs internes, jusqu'en chambre."
    )
    description = serializers.CharField(allow_blank=True)
    fee_xof = serializers.IntegerField()
    min_days = serializers.IntegerField()
    max_days = serializers.IntegerField()
    restricted_to = serializers.ListField(
        child=serializers.CharField(), help_text="Profils autorisés (vide : tout le monde)."
    )
    places = CampusPlaceSummarySerializer(many=True, help_text="Campus : lieux de remise proposés.")


class PaymentMethodSerializer(serializers.Serializer):
    id = serializers.CharField()
    label = serializers.CharField()
    kind = serializers.ChoiceField(choices=["mobile_money", "on_pickup"])
    online = serializers.BooleanField(help_text="Faux : choix enregistré sans demande de paiement.")


class PaymentConfigSerializer(serializers.Serializer):
    enabled = serializers.BooleanField()
    message = serializers.CharField(allow_blank=True)
    methods = PaymentMethodSerializer(many=True)


class LimitsSerializer(serializers.Serializer):
    max_qty_per_line = serializers.IntegerField()
    max_lines_per_order = serializers.IntegerField()


class PickupPointSummarySerializer(serializers.Serializer):
    id = serializers.IntegerField()
    code = serializers.CharField()
    name = serializers.CharField()
    address = serializers.CharField(allow_blank=True)
    opening_hours = serializers.CharField(allow_blank=True)


class LegalPageSummarySerializer(serializers.Serializer):
    slug = serializers.CharField()
    title = serializers.CharField()
    url = serializers.CharField()


class AppConfigSerializer(serializers.Serializer):
    shop = ShopSerializer()
    currency = serializers.CharField()
    mobile = MobileVersionSerializer()
    features = FeaturesSerializer()
    payment = PaymentConfigSerializer()
    limits = LimitsSerializer()
    pickup_points = PickupPointSummarySerializer(many=True)
    delivery_zones = DeliveryZoneSummarySerializer(many=True)
    legal_pages = LegalPageSummarySerializer(many=True)
    maintenance_mode = serializers.BooleanField()
