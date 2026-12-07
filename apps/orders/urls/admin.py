from rest_framework.routers import SimpleRouter

from apps.orders.views.admin import AdminOrderViewSet

router = SimpleRouter()
router.register("orders", AdminOrderViewSet, basename="admin-order")

urlpatterns = router.urls
