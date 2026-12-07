from django.urls import path

from . import views

urlpatterns = [
    path("auth/register/", views.RegisterView.as_view(), name="customer-register"),
    path("auth/login/", views.CustomerLoginView.as_view(), name="customer-login"),
    path("auth/refresh/", views.CustomerRefreshView.as_view(), name="customer-refresh"),
    path("auth/logout/", views.CustomerLogoutView.as_view(), name="customer-logout"),
    path("auth/password-reset/", views.PasswordResetView.as_view(), name="customer-password-reset"),
    path(
        "auth/password-reset/confirm/",
        views.PasswordResetConfirmView.as_view(),
        name="customer-password-reset-confirm",
    ),
    path("me/", views.MeView.as_view(), name="me"),
    path("me/change-password/", views.MeChangePasswordView.as_view(), name="me-change-password"),
    path("me/addresses/", views.AddressListView.as_view(), name="me-addresses"),
    path("me/addresses/<int:pk>/", views.AddressDetailView.as_view(), name="me-address"),
    path("me/orders/", views.MyOrdersView.as_view(), name="me-orders"),
    path("me/orders/<str:reference>/", views.MyOrderView.as_view(), name="me-order"),
    path("me/purchase-history/", views.PurchaseHistoryView.as_view(), name="me-purchase-history"),
    path("me/promo-codes/", views.MyPromoCodesView.as_view(), name="me-promo-codes"),
    path("me/data-export/", views.DataExportView.as_view(), name="me-data-export"),
    path("me/delete-account/", views.DeleteAccountView.as_view(), name="me-delete-account"),
]
