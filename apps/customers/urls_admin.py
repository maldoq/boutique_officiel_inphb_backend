from rest_framework.routers import SimpleRouter

from .admin_api import AdminCustomerViewSet

router = SimpleRouter()
router.register("customers", AdminCustomerViewSet, basename="admin-customer")

urlpatterns = router.urls
