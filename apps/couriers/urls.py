from django.urls import path
from rest_framework.routers import SimpleRouter

from . import views

router = SimpleRouter()
router.register("delivery/zones", views.DeliveryZoneViewSet, basename="admin-delivery-zone")
router.register("delivery/places", views.CampusPlaceViewSet, basename="admin-delivery-place")
router.register("delivery/couriers", views.CourierViewSet, basename="admin-courier")
router.register("delivery/shipments", views.DeliveryDispatchViewSet, basename="admin-delivery-shipment")
router.register("courier/deliveries", views.CourierDeliveryViewSet, basename="courier-delivery")

urlpatterns = [
    path("delivery/settings/", views.DeliverySettingsView.as_view(), name="admin-delivery-settings"),
    path("delivery/board/", views.DeliveryBoardView.as_view(), name="admin-delivery-board"),
    path("courier/me/", views.CourierMeView.as_view(), name="courier-me"),
    path("courier/queue/", views.CourierQueueView.as_view(), name="courier-queue"),
    *router.urls,
]
