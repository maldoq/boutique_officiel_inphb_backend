"""Scans de QR : résolution du code, enregistrement du scan, attribution des commandes aux boxes.

Seuls les scans sont enregistrés : la navigation des clients (consultations, panier) ne l'est pas.
La résolution vit ici et non dans `boxes` : elle écrit un événement, et `tracking` dépend de
`boxes` (C.2), jamais l'inverse.

Attribution (R06) : jamais à partir d'un box_code. Un source_qr_code ne suffit pas non plus (les codes
sont imprimés en vitrine, donc publics) : avec ATTRIBUTION_REQUIRES_SCAN, il faut que CE visiteur ait
réellement scanné CE QR (événement qr_scan écrit par le serveur) dans la fenêtre ATTRIBUTION_WINDOW_DAYS.
La box et le produit retenus sont ceux du scan : une réaffectation ultérieure du QR ne déplace pas
l'attribution. Le QR d'une box (sans produit) vaut pour tout article commandé ensuite.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from django.conf import settings
from django.utils import timezone

from apps.boxes.models import Box, QRCode, normalize_qr_code
from apps.catalog.models import Product
from apps.catalog.selectors import visible_products
from apps.core.exceptions import GoneError, NotFoundError

from .choices import EventType
from .models import TrackingEvent


@dataclass(frozen=True)
class QrResolution:
    qr: QRCode
    scanned_at: datetime
    recorded: bool  # False : même visiteur, même QR, dans la fenêtre anti-doublon


def resolve_qr(*, code: str, visitor_id: UUID, channel: str) -> QrResolution:
    """Valide un QR, enregistre le scan (horodatage serveur, R07) et renvoie box et produit (R06)."""
    normalized = normalize_qr_code(code)
    qr = (
        QRCode.objects.select_related("box", "product").filter(code=normalized).first()
        if normalized
        else None
    )
    if qr is None:
        raise NotFoundError("Ce QR code est inconnu.", code="qr_not_found")
    # Même règle de visibilité que le catalogue public : jamais de redirection vers une fiche 404.
    reachable = qr.is_box_qr or visible_products().filter(pk=qr.product_id).exists()
    if not (qr.is_active and qr.box.is_active and reachable):
        raise GoneError("Ce QR code n'est plus actif.", code="qr_inactive", details={"redirect_path": "/"})

    window_start = timezone.now() - timedelta(seconds=settings.QR_SCAN_DEDUP_SECONDS)
    previous = (
        TrackingEvent.objects.filter(
            event_type=EventType.QR_SCAN, qr=qr, visitor_id=visitor_id, occurred_at__gte=window_start
        )
        .order_by("-occurred_at")
        .first()
    )
    if previous is not None:  # un rafraîchissement de page n'est pas un nouveau scan
        return QrResolution(qr=qr, scanned_at=previous.occurred_at, recorded=False)
    event = TrackingEvent.objects.create(
        event_type=EventType.QR_SCAN,
        visitor_id=visitor_id,
        channel=channel,
        qr=qr,
        box=qr.box,
        product=qr.product,
    )
    return QrResolution(qr=qr, scanned_at=event.occurred_at, recorded=True)


# --- Attribution des commandes ------------------------------------------------------------


@dataclass(frozen=True)
class Attribution:
    qr: QRCode
    box: Box | None


def find_attribution(
    *, source_qr_code: str | None, product: Product | None, visitor_id: UUID
) -> Attribution | None:
    """Attribution déduite du code QR par le serveur (R06) ; None si rien n'est prouvable."""
    code = normalize_qr_code(source_qr_code or "")
    if not code or product is None:
        return None
    qr = QRCode.objects.filter(code=code).first()
    if qr is None:
        return None
    if not settings.ATTRIBUTION_REQUIRES_SCAN:
        return Attribution(qr=qr, box=qr.box) if qr.is_box_qr or qr.product_id == product.pk else None
    since = timezone.now() - timedelta(days=settings.ATTRIBUTION_WINDOW_DAYS)
    scan = (
        TrackingEvent.objects.filter(
            event_type=EventType.QR_SCAN, qr=qr, visitor_id=visitor_id, occurred_at__gte=since
        )
        .select_related("box")
        .order_by("-occurred_at")
        .first()
    )
    # Le produit et la box retenus sont ceux du scan (un QR désactivé ou réaffecté depuis reste valable).
    if scan is None or not (qr.is_box_qr or scan.product_id == product.pk):
        return None
    return Attribution(qr=qr, box=scan.box)
