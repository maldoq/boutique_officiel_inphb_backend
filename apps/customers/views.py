"""Comptes clients : /api/v1/auth/… (inscription, connexion, mot de passe) et /api/v1/me/… (espace client).

L'achat invité reste possible (D04) : ces routes sont facultatives pour commander. Elles répondent 404
`feature_disabled` tant que CUSTOMER_ACCOUNTS_ENABLED est faux.
"""

from django.conf import settings
from django.db.models import OuterRef, Prefetch, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import status
from rest_framework.exceptions import NotFound
from rest_framework.generics import ListAPIView
from rest_framework.permissions import AllowAny, BasePermission
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.authentication import CustomerJWTAuthentication
from apps.accounts.services import logout
from apps.core.exceptions import BusinessError
from apps.core.throttles import LoginThrottle, PasswordResetThrottle, RegisterThrottle
from apps.orders.models import Order, OrderItem
from apps.orders.serializers.public import OrderDetailSerializer

from . import services
from .models import CustomerAddress
from .serializers import (
    AddressInputSerializer,
    AddressSerializer,
    CustomerChangePasswordSerializer,
    CustomerLoginSerializer,
    CustomerOrderSummarySerializer,
    CustomerRefreshSerializer,
    CustomerSerializer,
    CustomerSessionSerializer,
    CustomerTokenPairSerializer,
    CustomerUpdateSerializer,
    DeleteAccountSerializer,
    DetailSerializer,
    PasswordResetConfirmSerializer,
    PasswordResetSerializer,
    PurchaseHistorySerializer,
    RegisterSerializer,
)

AUTH_TAGS = ["Comptes clients — Authentification"]
ME_TAGS = ["Comptes clients — Espace client"]


class FeatureDisabled(BusinessError):
    status_code, code = 404, "feature_disabled"


def _no_store(response: Response) -> Response:
    response["Cache-Control"] = "no-store"  # jetons et données personnelles : jamais en cache
    return response


def _session(user, tokens: dict) -> Response:
    return _no_store(Response(CustomerSessionSerializer({**tokens, "customer": user}).data))


class IsCustomer(BasePermission):
    message = "Connectez-vous à votre compte client."

    def has_permission(self, request, view):
        return services.is_customer(request.user)


class _AccountsEnabledMixin:
    def initial(self, request, *args, **kwargs):
        if not settings.CUSTOMER_ACCOUNTS_ENABLED:
            raise FeatureDisabled("Les comptes clients ne sont pas encore ouverts.")
        super().initial(request, *args, **kwargs)


class PublicAuthView(_AccountsEnabledMixin, APIView):
    authentication_classes = []
    permission_classes = [AllowAny]


class CustomerView(_AccountsEnabledMixin, APIView):
    authentication_classes = [CustomerJWTAuthentication]
    permission_classes = [IsCustomer]


# --- /auth/ ---------------------------------------------------------------------------------------


class RegisterView(PublicAuthView):
    throttle_classes = [RegisterThrottle]

    @extend_schema(
        tags=AUTH_TAGS,
        summary="Créer un compte client",
        request=RegisterSerializer,
        responses={201: CustomerSessionSerializer, 400: OpenApiResponse(description="validation_error")},
    )
    def post(self, request):
        serializer = RegisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user, tokens = services.register_customer(**serializer.validated_data)
        response = _session(user, tokens)
        response.status_code = status.HTTP_201_CREATED
        return response


class CustomerLoginView(PublicAuthView):
    throttle_classes = [LoginThrottle]

    @extend_schema(
        tags=AUTH_TAGS,
        summary="Connexion client",
        request=CustomerLoginSerializer,
        responses={200: CustomerSessionSerializer, 401: OpenApiResponse(description="invalid_credentials")},
    )
    def post(self, request):
        serializer = CustomerLoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user, tokens = services.login_customer(**serializer.validated_data, request=request)
        return _session(user, tokens)


class CustomerRefreshView(PublicAuthView):
    @extend_schema(
        tags=AUTH_TAGS,
        summary="Rafraîchir la session",
        request=CustomerRefreshSerializer,
        responses=CustomerTokenPairSerializer,
    )
    def post(self, request):
        serializer = CustomerRefreshSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        tokens = services.refresh_customer_session(refresh=serializer.validated_data["refresh"])
        return _no_store(Response(CustomerTokenPairSerializer(tokens).data))


class CustomerLogoutView(PublicAuthView):
    @extend_schema(
        tags=AUTH_TAGS, summary="Déconnexion", request=CustomerRefreshSerializer, responses={204: None}
    )
    def post(self, request):
        serializer = CustomerRefreshSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        logout(refresh=serializer.validated_data["refresh"])
        return Response(status=status.HTTP_204_NO_CONTENT)


class PasswordResetView(PublicAuthView):
    throttle_classes = [PasswordResetThrottle]

    @extend_schema(
        tags=AUTH_TAGS,
        summary="Mot de passe oublié",
        description="Réponse identique que le compte existe ou non (aucune énumération des comptes).",
        request=PasswordResetSerializer,
        responses=DetailSerializer,
    )
    def post(self, request):
        serializer = PasswordResetSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.request_password_reset(email=serializer.validated_data["email"])
        return Response({"detail": services.RESET_SENT_MESSAGE})


class PasswordResetConfirmView(PublicAuthView):
    throttle_classes = [PasswordResetThrottle]

    @extend_schema(
        tags=AUTH_TAGS,
        summary="Choisir un nouveau mot de passe",
        request=PasswordResetConfirmSerializer,
        responses={
            200: DetailSerializer,
            400: OpenApiResponse(description="invalid_token, validation_error"),
        },
    )
    def post(self, request):
        serializer = PasswordResetConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.confirm_password_reset(**serializer.validated_data)
        return Response({"detail": services.RESET_DONE_MESSAGE})


# --- /me/ -----------------------------------------------------------------------------------------


class MeView(CustomerView):
    @extend_schema(tags=ME_TAGS, summary="Mon profil", responses=CustomerSerializer)
    def get(self, request):
        return _no_store(Response(CustomerSerializer(request.user).data))

    @extend_schema(
        tags=ME_TAGS,
        summary="Modifier mon profil",
        request=CustomerUpdateSerializer,
        responses=CustomerSerializer,
    )
    def patch(self, request):
        serializer = CustomerUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        user = services.update_profile(user=request.user, data=serializer.validated_data)
        return _no_store(Response(CustomerSerializer(user).data))


class MeChangePasswordView(CustomerView):
    @extend_schema(
        tags=ME_TAGS,
        summary="Changer mon mot de passe",
        description="Ferme les autres sessions et renvoie de nouveaux jetons.",
        request=CustomerChangePasswordSerializer,
        responses=CustomerSessionSerializer,
    )
    def post(self, request):
        serializer = CustomerChangePasswordSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        tokens = services.change_customer_password(user=request.user, **serializer.validated_data)
        return _session(request.user, tokens)


class MyOrdersView(_AccountsEnabledMixin, ListAPIView):
    authentication_classes = [CustomerJWTAuthentication]
    permission_classes = [IsCustomer]
    serializer_class = CustomerOrderSummarySerializer

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):  # génération du schéma OpenAPI
            return Order.objects.none()
        units = (
            OrderItem.objects.filter(order=OuterRef("pk"))
            .values("order")
            .annotate(n=Sum("quantity"))
            .values("n")
        )
        items = OrderItem.objects.select_related("product").prefetch_related("product__images").order_by("id")
        return (
            services.customer_orders(self.request.user)
            .select_related("pickup_point")
            .prefetch_related(Prefetch("items", queryset=items))
            .annotate(items_count=Coalesce(Subquery(units), Value(0)))
            .order_by("-created_at")
        )

    @extend_schema(tags=ME_TAGS, summary="Mes commandes")
    def get(self, request, *args, **kwargs):
        return _no_store(super().get(request, *args, **kwargs))


class MyOrderView(CustomerView):
    @extend_schema(
        tags=ME_TAGS,
        summary="Une de mes commandes",
        description="404 pour une commande d'un autre compte, exactement comme pour une référence inconnue.",
        responses=OrderDetailSerializer,
    )
    def get(self, request, reference: str):
        order = (
            services.customer_orders(request.user)
            .select_related("pickup_point", "shipment__zone")
            .prefetch_related(
                "items__source_qr", "items__source_box", "items__product__images", "shipment__events"
            )
            .filter(public_reference="".join(reference.split()).upper())
            .first()
        )
        if order is None:
            raise NotFound()
        return _no_store(Response(OrderDetailSerializer(order, context={"request": request}).data))


def _addresses(user):
    return CustomerAddress.objects.filter(user=user).select_related("zone", "campus_place")


class AddressListView(CustomerView):
    @extend_schema(tags=ME_TAGS, summary="Mes adresses", responses=AddressSerializer(many=True))
    def get(self, request):
        return _no_store(Response(AddressSerializer(_addresses(request.user), many=True).data))

    @extend_schema(
        tags=ME_TAGS,
        summary="Ajouter une adresse",
        request=AddressInputSerializer,
        responses={201: AddressSerializer},
    )
    def post(self, request):
        serializer = AddressInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        address = services.add_address(user=request.user, data=serializer.validated_data)
        address = _addresses(request.user).get(pk=address.pk)
        return _no_store(Response(AddressSerializer(address).data, status=status.HTTP_201_CREATED))


class AddressDetailView(CustomerView):
    def _get(self, request, pk: int) -> CustomerAddress:
        address = _addresses(request.user).filter(pk=pk).first()
        if address is None:
            raise NotFound()
        return address

    @extend_schema(
        tags=ME_TAGS,
        summary="Modifier une adresse (ou en faire l'adresse principale)",
        request=AddressInputSerializer,
        responses=AddressSerializer,
    )
    def patch(self, request, pk: int):
        address = self._get(request, pk)
        serializer = AddressInputSerializer(address, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        services.update_address(address=address, data=serializer.validated_data)
        return _no_store(Response(AddressSerializer(self._get(request, pk)).data))

    @extend_schema(tags=ME_TAGS, summary="Supprimer une adresse", responses={204: None})
    def delete(self, request, pk: int):
        services.delete_address(address=self._get(request, pk))
        return Response(status=status.HTTP_204_NO_CONTENT)


class PurchaseHistoryView(CustomerView):
    @extend_schema(
        tags=ME_TAGS, summary="Mon historique de consommation", responses=PurchaseHistorySerializer
    )
    def get(self, request):
        data = services.purchase_history(request.user)
        return _no_store(Response(PurchaseHistorySerializer(data, context={"request": request}).data))


class MyPromoCodesView(CustomerView):
    @extend_schema(
        tags=ME_TAGS,
        summary="Mes avantages",
        description="Codes promo : module de Phase 2 non livré, la liste est vide.",
        responses={200: OpenApiTypes.OBJECT},
    )
    def get(self, request):
        return _no_store(Response([]))


def _my_reviews(user) -> list:
    from apps.reviews.models import ProductReview
    from apps.reviews.serializers import MyReviewSerializer

    reviews = ProductReview.objects.filter(customer=user).select_related("product")
    return MyReviewSerializer(reviews, many=True).data


class DataExportView(CustomerView):
    @extend_schema(
        tags=ME_TAGS,
        summary="Exporter mes données",
        description="Droit d'accès : profil, préférences, adresses, commandes et avis du compte, en JSON.",
        request=None,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        orders = (
            services.customer_orders(request.user)
            .select_related("pickup_point")
            .prefetch_related("items__source_qr", "items__source_box", "items__product__images")
            .order_by("-created_at")
        )
        export = {
            "generated_at": timezone.now(),
            "account": CustomerSerializer(request.user).data,
            "addresses": AddressSerializer(_addresses(request.user), many=True).data,
            "orders": OrderDetailSerializer(orders, many=True, context={"request": request}).data,
            "reviews": _my_reviews(request.user),
        }
        return _no_store(Response({"detail": "Export prêt.", "export": export}))


class DeleteAccountView(CustomerView):
    @extend_schema(
        tags=ME_TAGS,
        summary="Supprimer mon compte",
        description=(
            "Mot de passe exigé. Refusé (409 orders_in_progress) tant qu'une commande est en cours ; "
            "les commandes terminées sont détachées du compte et anonymisées."
        ),
        request=DeleteAccountSerializer,
        responses={204: None},
    )
    def post(self, request):
        serializer = DeleteAccountSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.delete_account(user=request.user, password=serializer.validated_data["password"])
        return Response(status=status.HTTP_204_NO_CONTENT)
