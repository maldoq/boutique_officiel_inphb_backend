"""Contrat de l'écran « Personnel & rôles » de l'admin Angular."""

from django.contrib.auth import get_user_model
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.accounts.capabilities import ROLES, sort_capabilities, user_capabilities, user_roles
from apps.accounts.staff import STAFF_ROLES
from apps.core.phone import InvalidPhoneNumber, normalize_phone


def _phone(value: str) -> str:
    if not value:
        return ""
    try:
        return normalize_phone(value)
    except InvalidPhoneNumber as exc:
        raise serializers.ValidationError(str(exc)) from exc


class StaffSerializer(serializers.ModelSerializer):
    roles = serializers.SerializerMethodField()
    role_labels = serializers.SerializerMethodField()
    capabilities = serializers.SerializerMethodField()

    class Meta:
        model = get_user_model()
        fields = [
            "id",
            "email",
            "first_name",
            "last_name",
            "phone",
            "roles",
            "role_labels",
            "capabilities",
            "is_active",
            "is_superuser",
            "must_change_password",
            "last_login",
            "created_at",
        ]
        read_only_fields = fields

    @extend_schema_field(serializers.ListField(child=serializers.CharField()))
    def get_roles(self, user):
        return [code for code in user_roles(user) if code in STAFF_ROLES]

    @extend_schema_field(serializers.ListField(child=serializers.CharField()))
    def get_role_labels(self, user):
        return [ROLES[code].label for code in self.get_roles(user)]

    @extend_schema_field(serializers.ListField(child=serializers.CharField()))
    def get_capabilities(self, user):
        return sort_capabilities(user_capabilities(user))


class StaffCreateSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=254)
    first_name = serializers.CharField(max_length=80)
    last_name = serializers.CharField(max_length=80)
    phone = serializers.CharField(max_length=30, required=False, allow_blank=True, default="")
    roles = serializers.ListField(child=serializers.CharField(max_length=40), allow_empty=False)

    validate_phone = staticmethod(_phone)


class StaffUpdateSerializer(serializers.Serializer):
    first_name = serializers.CharField(max_length=80, required=False)
    last_name = serializers.CharField(max_length=80, required=False)
    phone = serializers.CharField(max_length=30, required=False, allow_blank=True)
    roles = serializers.ListField(child=serializers.CharField(max_length=40), required=False)
    is_active = serializers.BooleanField(required=False)

    validate_phone = staticmethod(_phone)
