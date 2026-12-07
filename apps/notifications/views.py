"""Notifications du personnel : /api/v1/admin/notifications/…

- push/ : clé publique VAPID, appareils abonnés du membre connecté ;
- push/subscribe/, push/unsubscribe/, push/test/ : abonnement de l'appareil courant ;
- stock-settings/ : activation et heures des deux rappels quotidiens (lecture stock.view,
  modification settings.manage).
"""

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.authentication import JWTAuthentication
from apps.accounts.capabilities import SETTINGS_MANAGE, STOCK_MANAGE, STOCK_VIEW, user_capabilities
from apps.accounts.permissions import IsActiveStaff
from apps.audit.services import log_action
from apps.audit.viewsets import AdminAPIView
from apps.core.models import SiteSettings

from . import services
from .models import PushMessage, PushSubscription

TAGS = ["Admin — Notifications"]


class SubscribeSerializer(serializers.Serializer):
    endpoint = serializers.URLField(max_length=1000)
    keys = serializers.DictField(child=serializers.CharField(max_length=200))
    user_agent = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")

    def validate_keys(self, keys):
        if not keys.get("p256dh") or not keys.get("auth"):
            raise serializers.ValidationError("Clés p256dh et auth attendues.")
        return keys


class EndpointSerializer(serializers.Serializer):
    endpoint = serializers.CharField(max_length=1000)


class StockSettingsSerializer(serializers.ModelSerializer):
    class Meta:
        model = SiteSettings
        fields = ["stock_push_enabled", "stock_reminder_first", "stock_reminder_second"]


def _device(sub: PushSubscription) -> dict:
    return {
        "id": sub.pk,
        "label": sub.device_label,
        "endpoint": sub.endpoint,
        "created_at": sub.created_at,
        "last_success_at": sub.last_success_at,
    }


class StaffAPIView(APIView):
    """Tout membre actif du personnel (chacun gère ses propres appareils)."""

    authentication_classes = [JWTAuthentication]
    permission_classes = [IsActiveStaff]


class PushStatusView(StaffAPIView):
    @extend_schema(
        tags=TAGS, summary="Notifications : clé publique et appareils abonnés", responses=OpenApiTypes.OBJECT
    )
    def get(self, request):
        devices = PushSubscription.objects.filter(user=request.user, is_active=True)
        return Response(
            {
                "configured": services.push_configured(),
                "public_key": services.settings.VAPID_PUBLIC_KEY,
                "receives_stock_alerts": STOCK_MANAGE in user_capabilities(request.user),
                "devices": [_device(sub) for sub in devices],
            }
        )


class PushSubscribeView(StaffAPIView):
    @extend_schema(
        tags=TAGS, summary="Abonner cet appareil", request=SubscribeSerializer, responses=OpenApiTypes.OBJECT
    )
    def post(self, request):
        serializer = SubscribeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        sub, created = PushSubscription.objects.update_or_create(
            endpoint=data["endpoint"],
            defaults={
                "user": request.user,
                "p256dh": data["keys"]["p256dh"],
                "auth": data["keys"]["auth"],
                "user_agent": data["user_agent"][:255],
                "is_active": True,
                "failure_count": 0,
            },
        )
        return Response(_device(sub), status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)


class PushUnsubscribeView(StaffAPIView):
    @extend_schema(tags=TAGS, summary="Désabonner un appareil", request=EndpointSerializer, responses=None)
    def post(self, request):
        serializer = EndpointSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        PushSubscription.objects.filter(
            user=request.user, endpoint=serializer.validated_data["endpoint"]
        ).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class PushTestView(StaffAPIView):
    @extend_schema(tags=TAGS, summary="Envoyer une notification de test à mes appareils", request=None)
    def post(self, request):
        message = services.queue(
            kind=PushMessage.Kind.TEST,
            title="Notifications activées",
            body="Vous serez prévenu ici des ruptures et des stocks bas.",
            users=[request.user],
            url="/admin",
            tag="test",
        )
        return Response({"queued": bool(message)}, status=status.HTTP_202_ACCEPTED)


class StockSettingsView(AdminAPIView):
    required_capabilities = {
        "GET": STOCK_VIEW,
        "HEAD": STOCK_VIEW,
        "OPTIONS": STOCK_VIEW,
        "PATCH": SETTINGS_MANAGE,
    }

    @extend_schema(
        tags=TAGS,
        summary="Alertes de stock : activation et heures des rappels",
        responses=StockSettingsSerializer,
    )
    def get(self, request):
        return Response(StockSettingsSerializer(SiteSettings.load()).data)

    @extend_schema(
        tags=TAGS,
        summary="Modifier les alertes de stock",
        request=StockSettingsSerializer,
        responses=StockSettingsSerializer,
    )
    def patch(self, request):
        site = SiteSettings.load()
        serializer = StockSettingsSerializer(site, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        changes = {
            name: [str(getattr(site, name)), str(value)]
            for name, value in serializer.validated_data.items()
            if getattr(site, name) != value
        }
        serializer.save()
        if changes:
            log_action(
                actor=request.user, action="settings.stock_alerts", obj=site, changes=changes, request=request
            )
        return Response(StockSettingsSerializer(SiteSettings.load()).data)
