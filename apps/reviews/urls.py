from django.urls import path

from . import views

urlpatterns = [
    path("products/<slug:slug>/reviews/", views.ProductReviewListView.as_view(), name="product-reviews"),
    path("me/reviews/", views.MyReviewListView.as_view(), name="me-reviews"),
    path("me/reviews/<slug:slug>/", views.MyProductReviewView.as_view(), name="me-review"),
]
