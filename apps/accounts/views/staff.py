"""Personnel & rôles : /api/v1/admin/staff/… (capacité users.manage pour toute action)."""

from django.db.models import Q
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import mixins, status
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.accounts import staff as services
from apps.accounts.capabilities import CAPABILITY_LABELS, ROLES, USERS_MANAGE, sort_capabilities
from apps.accounts.serializers.staff import (
    StaffCreateSerializer,
    StaffSerializer,
    StaffUpdateSerializer,
)
from apps.accounts.viewsets import AdminViewSet

TAGS = ["Admin — Personnel"]
ALL_METHODS = {m: USERS_MANAGE for m in ("GET", "HEAD", "OPTIONS", "POST", "PATCH")}


@extend_schema(tags=TAGS)
class StaffViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, AdminViewSet):
    required_capabilities = ALL_METHODS
    serializer_class = StaffSerializer
    pagination_class = None
    http_method_names = ["get", "post", "patch", "head", "options"]

    def get_queryset(self):
        queryset = services.staff_queryset()
        params = self.request.query_params
        if params.get("role"):
            queryset = queryset.filter(groups__name=params["role"])
        if params.get("search"):
            term = params["search"].strip()
            queryset = queryset.filter(
                Q(first_name__icontains=term) | Q(last_name__icontains=term) | Q(email__icontains=term)
            )
        return queryset

    def _respond(self, user, extra=None, status_code=status.HTTP_200_OK):
        fresh = services.staff_queryset().get(pk=user.pk)
        return Response({**StaffSerializer(fresh).data, **(extra or {})}, status=status_code)

    @extend_schema(summary="Rôles attribuables et leurs droits", responses=OpenApiTypes.OBJECT)
    @action(detail=False, methods=["get"])
    def roles(self, request):
        return Response(
            [
                {
                    "code": code,
                    "label": ROLES[code].label,
                    "description": ROLES[code].description,
                    "capabilities": [
                        {"code": cap, "label": CAPABILITY_LABELS[cap]}
                        for cap in sort_capabilities(ROLES[code].capabilities)
                    ],
                }
                for code in services.STAFF_ROLES
            ]
        )

    @extend_schema(
        summary="Ajouter un membre du personnel",
        description="Le mot de passe temporaire n'est renvoyé qu'une fois ; il devra être changé.",
        request=StaffCreateSerializer,
        responses={201: StaffSerializer},
    )
    def create(self, request):
        serializer = StaffCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user, password = services.create_staff(
            data=serializer.validated_data, actor=request.user, request=request
        )
        return self._respond(user, {"temporary_password": password}, status.HTTP_201_CREATED)

    @extend_schema(summary="Modifier (identité, rôles, activation)", request=StaffUpdateSerializer)
    def partial_update(self, request, pk=None):
        target = self.get_object()
        serializer = StaffUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        services.update_staff(
            target=target, data=serializer.validated_data, actor=request.user, request=request
        )
        return self._respond(target)

    @extend_schema(summary="Nouveau mot de passe temporaire", request=None)
    @action(detail=True, methods=["post"], url_path="reset-password")
    def reset_password(self, request, pk=None):
        target = self.get_object()
        password = services.reset_staff_password(target=target, actor=request.user, request=request)
        return self._respond(target, {"temporary_password": password})
