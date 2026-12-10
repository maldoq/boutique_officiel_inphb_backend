"""Traçabilité : qui a fait quoi dans l'administration (GET /api/v1/admin/audit/).

Uniquement les actions du personnel (administrateurs, agents, livreurs) : ni les clients, ni les
opérations automatiques du système.
"""

from django.apps import apps as django_apps
from django.contrib.auth import get_user_model
from django.core.exceptions import FieldDoesNotExist
from django.db.models import Q
from django_filters import rest_framework as filters
from drf_spectacular.utils import extend_schema, extend_schema_field
from rest_framework import mixins, serializers
from rest_framework.response import Response

from apps.accounts.capabilities import AUDIT_VIEW, ROLES, user_roles
from apps.core.filters import DateRangeForm
from apps.couriers.models import AssignmentMode
from apps.inventory.choices import StockReason
from apps.orders.choices import ShipmentStatus

from .labels import DOMAIN_LABELS, FIELD_LABELS, action_label, domain_label, domains_for
from .models import AuditLog
from .viewsets import AdminViewSet

READ = {"GET": AUDIT_VIEW, "HEAD": AUDIT_VIEW, "OPTIONS": AUDIT_VIEW}
# Valeurs journalisées qui ne sont pas un champ de l'objet concerné.
VALUE_CHOICES = {
    "shipment_status": ShipmentStatus.choices,
    "mode": AssignmentMode.choices,
    "reason": StockReason.choices,
}
MODULES = list(dict.fromkeys(DOMAIN_LABELS.values()))


def staff_entries():
    """Entrées d'un membre du personnel ; un compte supprimé depuis reste lisible par son e-mail."""
    return AuditLog.objects.filter(
        Q(actor__is_staff=True) | Q(actor__isnull=True) & ~Q(actor_email="")
    ).order_by("-created_at", "-id")


def field_label(entry: AuditLog, name: str) -> str:
    if name in FIELD_LABELS:
        return FIELD_LABELS[name]
    try:
        return str(django_apps.get_model(entry.object_type)._meta.get_field(name).verbose_name)
    except (LookupError, ValueError, FieldDoesNotExist, AttributeError):
        return name.replace("_", " ")


def readable(entry: AuditLog, name: str, value) -> str | None:
    """Valeur telle qu'on la lit : « En attente » et non « pending », « oui » et non True."""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return "oui" if value else "non"
    if isinstance(value, dict):
        return ", ".join(f"{field_label(entry, key)} : {readable(entry, key, v)}" for key, v in value.items())
    if isinstance(value, list):
        return ", ".join(str(readable(entry, name, item)) for item in value) or None
    if name == "roles" and value in ROLES:
        return ROLES[value].label
    choices = VALUE_CHOICES.get(name)
    if choices is None:
        try:
            choices = django_apps.get_model(entry.object_type)._meta.get_field(name).choices
        except (LookupError, ValueError, FieldDoesNotExist, AttributeError):
            choices = None
    return str(dict(choices or []).get(value, value))


class AuditChangeSerializer(serializers.Serializer):
    field = serializers.CharField()
    label = serializers.CharField()
    before = serializers.CharField(allow_null=True)
    after = serializers.CharField(allow_null=True)


class AuditEntrySerializer(serializers.ModelSerializer):
    actor_name = serializers.SerializerMethodField()
    module = serializers.SerializerMethodField()
    action_label = serializers.SerializerMethodField()
    changes = serializers.SerializerMethodField()

    class Meta:
        model = AuditLog
        fields = [
            "id",
            "created_at",
            "actor_id",
            "actor_name",
            "actor_email",
            "module",
            "action",
            "action_label",
            "object_type",
            "object_id",
            "object_repr",
            "changes",
            "ip_address",
        ]
        read_only_fields = fields

    def get_actor_name(self, entry) -> str:
        return (entry.actor.get_full_name() if entry.actor else "") or entry.actor_email

    def get_module(self, entry) -> str:
        return domain_label(entry.action)

    def get_action_label(self, entry) -> str:
        return action_label(entry.action)

    @extend_schema_field(AuditChangeSerializer(many=True))
    def get_changes(self, entry):
        rows = []
        for name, value in (entry.changes or {}).items():
            before, after = value if isinstance(value, list) and len(value) == 2 else (None, value)
            before, after = readable(entry, name, before), readable(entry, name, after)
            if before is None and after is None:
                continue
            rows.append({"field": name, "label": field_label(entry, name), "before": before, "after": after})
        return rows


class AuditFilter(filters.FilterSet):
    """Dates incluses, au fuseau de la boutique."""

    actor = filters.NumberFilter(field_name="actor_id")
    module = filters.ChoiceFilter(choices=[(name, name) for name in MODULES], method="filter_module")
    search = filters.CharFilter(method="filter_search", max_length=100, label="Objet, auteur")
    date_from = filters.DateFilter(field_name="created_at", lookup_expr="date__gte")
    date_to = filters.DateFilter(field_name="created_at", lookup_expr="date__lte")

    class Meta:
        model = AuditLog
        fields = []
        form = DateRangeForm

    def filter_module(self, queryset, name, value):
        condition = Q()
        for domain in domains_for(value):
            condition |= Q(action__startswith=f"{domain}.")
        return queryset.filter(condition)

    def filter_search(self, queryset, name, value):
        value = value.strip()
        return queryset.filter(
            Q(object_repr__icontains=value)
            | Q(actor_email__icontains=value)
            | Q(actor__last_name__icontains=value)
            | Q(actor__first_name__icontains=value)
        )


@extend_schema(tags=["Admin — Traçabilité"])
class AuditLogViewSet(mixins.ListModelMixin, AdminViewSet):
    required_capabilities = READ
    serializer_class = AuditEntrySerializer
    filter_backends = [filters.DjangoFilterBackend]
    filterset_class = AuditFilter

    def get_queryset(self):
        return staff_entries().select_related("actor")

    @extend_schema(summary="Choix des filtres : membres du personnel et modules")
    def filter_options(self, request):
        actors = (
            get_user_model()
            .objects.filter(is_staff=True, audit_logs__isnull=False)
            .distinct()
            .order_by("last_name", "first_name", "email")
        )
        return Response(
            {
                "actors": [
                    {
                        "id": user.pk,
                        "name": user.get_full_name() or user.email,
                        "role": ", ".join(ROLES[code].label for code in user_roles(user)),
                    }
                    for user in actors
                ],
                "modules": MODULES,
            }
        )
