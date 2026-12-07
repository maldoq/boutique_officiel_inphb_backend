from rest_framework.routers import SimpleRouter

from .views import AdminReviewViewSet

router = SimpleRouter()
router.register("reviews", AdminReviewViewSet, basename="admin-review")

urlpatterns = router.urls
