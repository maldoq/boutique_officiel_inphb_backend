"""Donne son propre QR à chaque box déjà enregistrée."""

from django.conf import settings
from django.db import migrations
from django.utils import timezone

from apps.core.codes import unique_code


def create_box_qr(apps, schema_editor):
    Box = apps.get_model("boxes", "Box")
    QRCode = apps.get_model("boxes", "QRCode")
    for box in Box.objects.exclude(qr_codes__in=QRCode.objects.filter(product__isnull=True, is_active=True)):
        QRCode.objects.create(
            box=box,
            product=None,
            code=unique_code(QRCode, "code", settings.QR_CODE_LENGTH),
            is_active=True,
            activated_at=timezone.now(),
        )


class Migration(migrations.Migration):
    dependencies = [("boxes", "0002_box_qr_codes")]

    operations = [migrations.RunPython(create_box_qr, migrations.RunPython.noop)]
