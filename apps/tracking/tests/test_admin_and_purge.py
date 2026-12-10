"""Purge des scans et de l'ancien suivi de navigation."""

import uuid
from datetime import timedelta

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone
from freezegun import freeze_time

from apps.tracking.models import TrackingEvent

pytestmark = pytest.mark.django_db


def event(**fields):
    defaults = {"event_type": "product_view", "visitor_id": uuid.uuid4()}
    return TrackingEvent.objects.create(**{**defaults, **fields})


def test_navigation_des_clients_plus_enregistree(api_client):
    """Seuls les scans de QR sont mesurés : plus aucune route n'accepte d'événement de navigation."""
    response = api_client.post(
        "/api/v1/tracking/events/", {"event_type": "product_view", "product_id": 1}, format="json"
    )
    assert response.status_code == 404
    assert not TrackingEvent.objects.exists()


# --- Purge de rétention -----------------------------------------------------------------------


def test_purge_supprime_seulement_les_evenements_expires(capsys):
    now = timezone.now()
    with freeze_time(now - timedelta(days=800)):
        old = [event() for _ in range(3)]
    with freeze_time(now - timedelta(days=700)):
        recent = event()
    call_command("purge_tracking", "--batch-size", "2")
    assert set(TrackingEvent.objects.values_list("id", flat=True)) == {recent.pk}
    assert "3 événement(s)" in capsys.readouterr().out
    assert not TrackingEvent.objects.filter(pk__in=[e.pk for e in old]).exists()


def test_purge_simulation_et_duree_personnalisee(capsys):
    with freeze_time(timezone.now() - timedelta(days=40)):
        event()
    call_command("purge_tracking", "--days", "30", "--dry-run")
    assert "1 événement(s)" in capsys.readouterr().out
    assert TrackingEvent.objects.count() == 1
    call_command("purge_tracking", "--days", "30")
    assert TrackingEvent.objects.count() == 0


@pytest.mark.parametrize("args", [["--days", "0"], ["--batch-size", "0"]])
def test_purge_parametres_invalides(args):
    with pytest.raises(CommandError):
        call_command("purge_tracking", *args)


def test_purge_de_l_ancien_suivi_de_navigation(capsys):
    scan = event(event_type="qr_scan")
    event(event_type="product_view")
    event(event_type="order_created")
    call_command("purge_tracking", "--client-events", "--dry-run")
    assert "2 événement(s)" in capsys.readouterr().out
    call_command("purge_tracking", "--client-events")
    assert list(TrackingEvent.objects.all()) == [scan]
