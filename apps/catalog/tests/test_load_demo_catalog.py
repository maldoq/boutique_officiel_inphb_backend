"""Commande load_demo_catalog : chargement complet, relançable, simulation, garde-fou hors DEBUG."""

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.boxes.models import Box, QRCode
from apps.catalog.models import Category, Product, ProductImage, ProductVariant
from apps.inventory.selectors import stock_drift

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _debug_and_media(settings, tmp_path):
    settings.DEBUG = True
    settings.MEDIA_ROOT = tmp_path


def test_chargement_complet_et_relancable(capsys):
    call_command("load_demo_catalog")
    assert Category.objects.count() == 3
    assert Product.objects.count() == 12
    assert ProductVariant.objects.count() == 29
    assert ProductImage.objects.count() == 15
    polo = Product.objects.get(reference="INP-TEX-001")
    assert polo.compare_at_price_xof == 15000 and polo.is_featured
    assert {v.label: v.stock_quantity for v in polo.variants.all()} == {
        "S / Vert": 6,
        "M / Vert": 2,
        "L / Vert": 9,
        "XL / Vert": 0,
    }
    assert polo.images.get(is_main=True).thumbnail
    assert not stock_drift().exists()  # stocks passés par l'historique des mouvements
    # Le polo vert est dans deux boxes, avec deux QR distincts ; la box Sud est inactive.
    assert QRCode.objects.filter(product=polo, is_active=True).count() == 2
    assert not Box.objects.get(code="BOX-SUD-01").is_active
    assert QRCode.objects.filter(is_active=True, product__isnull=False).count() == 8
    assert "12 produits" in capsys.readouterr().out
    assert QRCode.objects.filter(product=None).count() == Box.objects.count()  # un QR par box

    call_command("load_demo_catalog")
    assert Product.objects.count() == 12 and QRCode.objects.filter(product__isnull=False).count() == 9


def test_simulation_n_enregistre_rien():
    call_command("load_demo_catalog", "--dry-run")
    assert not Product.objects.exists() and not Box.objects.exists()


def test_refuse_hors_debug(settings):
    settings.DEBUG = False
    with pytest.raises(CommandError):
        call_command("load_demo_catalog")
    assert not Product.objects.exists()
