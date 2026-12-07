from django.urls import path

from . import views

urlpatterns = [
    path("notifications/push/", views.PushStatusView.as_view(), name="admin-push-status"),
    path("notifications/push/subscribe/", views.PushSubscribeView.as_view(), name="admin-push-subscribe"),
    path(
        "notifications/push/unsubscribe/", views.PushUnsubscribeView.as_view(), name="admin-push-unsubscribe"
    ),
    path("notifications/push/test/", views.PushTestView.as_view(), name="admin-push-test"),
    path("notifications/stock-settings/", views.StockSettingsView.as_view(), name="admin-stock-settings"),
]
