"""Notifications Web Push : abonnements, alertes de stock immédiates, rappels quotidiens."""

import datetime
from unittest import mock

import pytest
from django.utils import timezone

from apps.catalog.tests.factories import VariantFactory
from apps.core.models import SiteSettings
from apps.inventory import services as stock
from apps.notifications import services
from apps.notifications.models import PushMessage, PushSubscription, ReminderRun

pytestmark = pytest.mark.django_db

SUB = {
    "endpoint": "https://fcm.googleapis.com/fcm/send/abc123",
    "keys": {"p256dh": "BPk-cle-publique", "auth": "secret-auth"},
    "user_agent": "Mozilla/5.0 (Windows NT 10.0) Chrome/130.0",
}


@pytest.fixture
def sent():
    """Remplace l'envoi réseau : liste des (endpoint, payload) envoyés."""
    calls = []

    def fake(subscription, payload):
        calls.append((subscription.endpoint, payload))
        return True

    with mock.patch.object(services, "_send_one", side_effect=fake):
        yield calls


@pytest.fixture
def manager(admin_api_client):
    client = admin_api_client("GESTIONNAIRE_CATALOGUE")
    assert client.post("/api/v1/admin/notifications/push/subscribe/", SUB, format="json").status_code == 201
    return client


def test_abonnement_et_statut(manager):
    data = manager.get("/api/v1/admin/notifications/push/").json()
    assert data["configured"] is True
    assert data["receives_stock_alerts"] is True
    assert data["devices"][0]["label"] == "Chrome sur Windows"
    # Réabonnement du même navigateur : pas de doublon.
    assert manager.post("/api/v1/admin/notifications/push/subscribe/", SUB, format="json").status_code == 200
    assert PushSubscription.objects.count() == 1
    manager.post(
        "/api/v1/admin/notifications/push/unsubscribe/", {"endpoint": SUB["endpoint"]}, format="json"
    )
    assert PushSubscription.objects.count() == 0


def test_tout_le_personnel_peut_s_abonner_mais_pas_un_anonyme(admin_api_client, api_client):
    marketing = admin_api_client("MARKETING")
    assert marketing.get("/api/v1/admin/notifications/push/").json()["receives_stock_alerts"] is False
    assert api_client.get("/api/v1/admin/notifications/push/").status_code == 401


def test_alerte_immediate_quand_le_stock_passe_sous_le_seuil(
    manager, sent, django_capture_on_commit_callbacks
):
    variant = VariantFactory(stock_quantity=5, low_stock_threshold=3)
    with django_capture_on_commit_callbacks(execute=True):
        from django.db import transaction

        with transaction.atomic():
            stock.apply_movement(variant=variant, delta=-1, reason="order_reserved")  # 4 : au-dessus du seuil
    assert sent == []
    with django_capture_on_commit_callbacks(execute=True):
        from django.db import transaction

        with transaction.atomic():
            stock.apply_movement(variant=variant, delta=-2, reason="order_reserved")  # 2 : stock bas
    assert len(sent) == 1 and "Stock bas" in sent[0][1]
    with django_capture_on_commit_callbacks(execute=True):
        from django.db import transaction

        with transaction.atomic():
            stock.apply_movement(variant=variant, delta=-2, reason="order_reserved")  # 0 : rupture
    assert len(sent) == 2 and "Rupture" in sent[1][1]
    assert PushMessage.objects.filter(kind="stock_alert", sent_at__isnull=False).count() == 2


def test_alertes_coupees_dans_les_reglages(manager, sent, django_capture_on_commit_callbacks):
    site = SiteSettings.load()
    site.stock_push_enabled = False
    site.save()
    variant = VariantFactory(stock_quantity=1, low_stock_threshold=3)
    with django_capture_on_commit_callbacks(execute=True):
        from django.db import transaction

        with transaction.atomic():
            stock.apply_movement(variant=variant, delta=-1, reason="order_reserved")
    assert sent == []


def _at(hour, minute=0, day=4):
    return timezone.make_aware(datetime.datetime(2026, 12, day, hour, minute))


def test_rappels_deux_fois_par_jour(manager, sent, django_capture_on_commit_callbacks):
    VariantFactory(stock_quantity=0)
    VariantFactory(stock_quantity=1, low_stock_threshold=3)
    with django_capture_on_commit_callbacks(execute=True):
        assert services.send_stock_reminder(_at(7, 59)) is None  # avant le premier créneau
        first = services.send_stock_reminder(_at(8, 5))
        assert services.send_stock_reminder(_at(9)) is None  # déjà envoyé ce matin
        second = services.send_stock_reminder(_at(14, 10))
        assert services.send_stock_reminder(_at(18)) is None
        assert services.send_stock_reminder(_at(8, 1, day=5)) is not None  # lendemain
    assert first and second
    assert "1 en rupture, 1 en stock bas" in first.body
    assert len(sent) == 3
    assert ReminderRun.objects.count() == 3


def test_creneau_manque_rattrape_une_seule_fois(manager, sent):
    VariantFactory(stock_quantity=0)
    # Serveur arrêté le matin : à 15 h, un seul rappel (le créneau de 14 h), pas deux.
    assert services.send_stock_reminder(_at(15)) is not None
    assert services.send_stock_reminder(_at(15, 5)) is None
    assert set(ReminderRun.objects.values_list("slot", flat=True)) == {1, 2}


def test_pas_de_rappel_sans_alerte(manager, sent):
    VariantFactory(stock_quantity=50)
    assert services.send_stock_reminder(_at(8, 30)) is None


def test_reglage_des_heures(admin_api_client):
    url = "/api/v1/admin/notifications/stock-settings/"
    assert admin_api_client("GESTIONNAIRE_CATALOGUE").patch(url, {}, format="json").status_code == 403
    admin = admin_api_client("ADMIN_GENERAL")
    response = admin.patch(
        url, {"stock_reminder_first": "07:30", "stock_reminder_second": "16:00"}, format="json"
    )
    assert response.status_code == 200
    assert response.json()["stock_reminder_first"] == "07:30:00"
    assert services.due_slot(_at(7, 45)) == 1


def test_abonnement_expire_desactive():
    from apps.accounts.tests.factories import UserFactory

    user = UserFactory(roles=["ADMIN_GENERAL"])
    sub = PushSubscription.objects.create(user=user, endpoint="https://push.example/x", p256dh="k", auth="a")
    message = PushMessage.objects.create(kind="test", title="T", body="B")
    message.recipients.set([user])
    from pywebpush import WebPushException

    gone = mock.Mock(status_code=410)
    with mock.patch("pywebpush.webpush", side_effect=WebPushException("gone", response=gone)):
        services.deliver(message)
    sub.refresh_from_db()
    assert sub.is_active is False
    message.refresh_from_db()
    assert message.sent_at is None and message.attempts == 1
