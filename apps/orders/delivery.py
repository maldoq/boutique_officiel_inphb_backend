"""Livraison : zones, expédition et suivi.

Ouverte depuis l'administration (paramètres de la boutique, onglet Livraisons) ; DELIVERY_ENABLED
(variable d'environnement) la force ouverte pour le développement et les tests. Deux familles de
zones : le campus (livreurs internes, jusqu'en chambre) et le reste du pays (livreurs externes).

Le suivi est une suite d'étapes horodatées et inaltérables (ShipmentEvent). Chaque étape fait avancer
le statut de la commande, seul point d'entrée pour « Expédiée » et « Livrée » :

    préparation du colis        → commande « En préparation »
    prête (file des livreurs)   → commande « Prête » : attend qu'un livreur la prenne
    remis au livreur / en route → commande « Expédiée »
    livrée                      → commande « Livrée »
    retournée / annulée         → commande « Annulée » (stock remis en vente, motif obligatoire)

Une tentative échouée est comptée sans changer le statut. Une expédition terminée ne bouge plus.
"""

from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.audit.services import log_action
from apps.core.exceptions import BusinessError, ConflictError
from apps.core.models import SiteSettings

from .choices import (
    INTERNAL_AFFILIATIONS,
    SHIPMENT_FINAL,
    FulfillmentMethod,
    OrderStatus,
    ShipmentStatus,
    ZoneKind,
)
from .models import CampusPlace, DeliveryZone, Order, Shipment, ShipmentEvent, normalize_room_code

SHIPMENT_FIELDS = (
    "carrier",
    "tracking_number",
    "tracking_url",
    "courier_name",
    "courier_phone",
    "estimated_delivery_date",
    "recipient_name",
    "recipient_phone",
    "city",
    "district",
    "address_line",
    "landmark",
    "instructions",
    "room_code",
    "latitude",
    "longitude",
)
# Étape du suivi → statut de commande visé (None : le statut ne change pas).
ORDER_STATUS_FOR_STEP = {
    ShipmentStatus.PENDING: None,
    ShipmentStatus.PREPARING: OrderStatus.PREPARING,
    ShipmentStatus.READY: OrderStatus.READY_FOR_PICKUP,
    ShipmentStatus.ASSIGNED: None,
    ShipmentStatus.HANDED_TO_CARRIER: OrderStatus.SHIPPED,
    ShipmentStatus.IN_TRANSIT: OrderStatus.SHIPPED,
    ShipmentStatus.OUT_FOR_DELIVERY: OrderStatus.SHIPPED,
    ShipmentStatus.FAILED_ATTEMPT: None,
    ShipmentStatus.DELIVERED: OrderStatus.DELIVERED,
    ShipmentStatus.RETURNED: OrderStatus.CANCELLED,
    ShipmentStatus.CANCELLED: OrderStatus.CANCELLED,
}


# Avancement de la commande livrée : une étape « en arrière » ne fait jamais reculer la commande.
_RANK = {
    OrderStatus.PENDING: 0,
    OrderStatus.PREPARING: 1,
    OrderStatus.READY_FOR_PICKUP: 2,
    OrderStatus.SHIPPED: 3,
    OrderStatus.DELIVERED: 4,
}


class DeliveryUnavailable(BusinessError):
    status_code, code = 400, "delivery_unavailable"


class DeliveryZoneUnavailable(BusinessError):
    status_code, code = 400, "delivery_zone_unavailable"


class ShipmentClosed(ConflictError):
    code = "shipment_closed"


class CampusDeliveryRestricted(BusinessError):
    status_code, code = 400, "campus_delivery_restricted"


def delivery_enabled() -> bool:
    return bool(settings.DELIVERY_ENABLED) or SiteSettings.load().delivery_enabled


def open_zone_kinds() -> list[str]:
    """Familles de zones ouvertes : chacune s'active à part (livreurs internes / externes)."""
    if not delivery_enabled():
        return []
    site = SiteSettings.load()
    kinds = []
    if site.campus_delivery_enabled:
        kinds.append(ZoneKind.CAMPUS)
    if site.national_delivery_enabled:
        kinds.append(ZoneKind.NATIONAL)
    return kinds


def active_zones():
    return DeliveryZone.objects.filter(is_active=True, kind__in=open_zone_kinds()).order_by(
        "position", "name", "id"
    )


def zones_for_app_config(request) -> list[dict]:
    """Section « delivery_zones » de GET /api/v1/app/config/ (vide tant que la livraison est fermée)."""
    if not delivery_enabled():
        return []
    return [
        {
            "id": zone.pk,
            "code": zone.code,
            "name": zone.name,
            "kind": zone.kind,
            "description": zone.description,
            "fee_xof": zone.fee_xof,
            "min_days": zone.min_days,
            "max_days": zone.max_days,
            # Campus : réservé aux étudiants et au personnel ; remise en chambre ou à un lieu.
            "restricted_to": sorted(INTERNAL_AFFILIATIONS) if zone.kind == ZoneKind.CAMPUS else [],
            "places": [
                {"id": place.pk, "name": place.name, "description": place.description}
                for place in zone.places.all()
                if place.is_active
            ],
        }
        for zone in active_zones().prefetch_related("places")
    ]


# --- Création (appelée par la création de commande, dans sa transaction) -------------------------


def prepare_delivery(address: dict | None, affiliation: str = "") -> tuple[DeliveryZone, int]:
    """Vérifie que la livraison est ouverte et la zone desservie ; renvoie (zone, frais serveur).

    Campus : réservé aux étudiants et au personnel ; il faut une chambre (ex. G72) ou un lieu de remise.
    Hors campus : une adresse ou un point de repère (vérifié par le sérialiseur).
    """
    if not delivery_enabled():
        raise DeliveryUnavailable(
            "La livraison n'est pas encore disponible : choisissez le retrait en boutique.",
            details={"fulfillment_method": ["Livraison bientôt disponible."]},
        )
    if not address:
        raise ValidationError({"delivery": ["L'adresse de livraison est obligatoire."]})
    zone = active_zones().filter(pk=address.get("zone_id")).first()
    if zone is None:
        raise DeliveryZoneUnavailable(
            "Cette zone n'est pas desservie.", details={"delivery": {"zone_id": [address.get("zone_id")]}}
        )
    if zone.kind == ZoneKind.CAMPUS:
        if affiliation not in INTERNAL_AFFILIATIONS:
            raise CampusDeliveryRestricted(
                "La livraison sur le campus est réservée aux étudiants et au personnel de l'INP-HB.",
                details={"customer": {"affiliation": ["Étudiant(e) ou personnel INP-HB attendu."]}},
            )
        place_id = address.get("campus_place_id")
        if place_id and not zone.places.filter(pk=place_id, is_active=True).exists():
            raise ValidationError({"delivery": {"campus_place_id": ["Lieu de remise inconnu."]}})
        if not (normalize_room_code(address.get("room_code")) or place_id):
            raise ValidationError(
                {"delivery": {"room_code": ["Indiquez votre chambre (ex. G72) ou un lieu de remise."]}}
            )
    elif not (address.get("address_line") or address.get("landmark")):
        raise ValidationError(
            {"delivery": {"landmark": ["Indiquez une adresse ou un point de repère pour le livreur."]}}
        )
    return zone, zone.fee_xof  # frais fixés par le serveur, jamais par le client (R01)


def create_shipment(*, order: Order, address: dict, zone: DeliveryZone, fee_xof: int) -> Shipment:
    today = timezone.localdate()
    place = None
    if zone.kind == ZoneKind.CAMPUS and address.get("campus_place_id"):
        place = CampusPlace.objects.filter(pk=address["campus_place_id"], zone=zone).first()
    shipment = Shipment.objects.create(
        room_code=normalize_room_code(address.get("room_code")) if zone.kind == ZoneKind.CAMPUS else "",
        campus_place=place,
        order=order,
        zone=zone,
        fee_xof=fee_xof,
        recipient_name=address.get("recipient_name")
        or f"{order.customer_first_name} {order.customer_last_name}".strip(),
        recipient_phone=address.get("recipient_phone") or order.customer_phone,
        city=address.get("city") or ("Yamoussoukro" if zone.kind == ZoneKind.CAMPUS else ""),
        district=address.get("district", ""),
        address_line=address.get("address_line", ""),
        landmark=address.get("landmark", "") or (place.name if place else ""),
        instructions=address.get("instructions", ""),
        latitude=address.get("latitude"),
        longitude=address.get("longitude"),
        estimated_delivery_date=today + timedelta(days=zone.max_days),
    )
    ShipmentEvent.objects.create(
        shipment=shipment,
        status=ShipmentStatus.PENDING,
        occurred_at=timezone.now(),
        location=zone.name,
        note="Commande enregistrée pour livraison",
        source="system",
    )
    return shipment


def on_order_ready(*, order: Order, user, source: str = "staff") -> None:
    """Commande livrée passée « Prête » : elle entre dans la file d'attente des livreurs.

    Appelée par change_order_status (dans sa transaction). La répartition automatique, si elle est
    activée, est déclenchée après validation (signal order_status_changed → apps.couriers).
    """
    shipment = getattr(order, "shipment", None)
    if shipment is None or shipment.status in SHIPMENT_FINAL or shipment.status == ShipmentStatus.READY:
        return
    shipment.status = ShipmentStatus.READY
    shipment.save(update_fields=["status", "updated_at"])
    ShipmentEvent.objects.create(
        shipment=shipment,
        status=ShipmentStatus.READY,
        occurred_at=timezone.now(),
        location=shipment.zone.name if shipment.zone else "",
        note="Colis prêt : en attente d'un livreur",
        source=source,
        created_by=user,
    )


# --- Gestion par le personnel ------------------------------------------------------------------


def _shipment_of(order: Order) -> Shipment:
    if order.fulfillment_method != FulfillmentMethod.DELIVERY or not hasattr(order, "shipment"):
        raise ConflictError(
            "Cette commande n'est pas livrée : elle se retire en boutique.", code="not_a_delivery"
        )
    return order.shipment


@transaction.atomic
def update_shipment(*, order: Order, data: dict, user, request=None) -> Shipment:
    """Transporteur, numéro de suivi, livreur, date estimée ou correction d'adresse (audité)."""
    shipment = Shipment.objects.select_for_update().get(pk=_shipment_of(order).pk)
    if shipment.status in SHIPMENT_FINAL:
        raise ShipmentClosed("Cette livraison est terminée : elle ne se modifie plus.")
    changes = {}
    for name in SHIPMENT_FIELDS:
        if name in data and getattr(shipment, name) != data[name]:
            changes[name] = [getattr(shipment, name), data[name]]
            setattr(shipment, name, data[name])
    if changes:
        shipment.full_clean(exclude=["order", "zone"])
        shipment.save()
        log_action(actor=user, action="shipment.update", obj=order, changes=changes, request=request)
    return shipment


@transaction.atomic
def add_shipment_event(
    *,
    order: Order,
    status: str,
    user,
    occurred_at=None,
    location: str = "",
    note: str = "",
    reason: str = "",
    received_by: str = "",
    source: str = "staff",
    request=None,
) -> ShipmentEvent:
    """Ajoute une étape au suivi et fait avancer la commande en conséquence (tout ou rien)."""
    from .services import change_order_status  # import local : services importe ce module

    shipment = Shipment.objects.select_for_update().get(pk=_shipment_of(order).pk)
    if shipment.status in SHIPMENT_FINAL:
        raise ShipmentClosed("Cette livraison est terminée : aucune étape ne peut être ajoutée.")
    target = ORDER_STATUS_FOR_STEP[status]
    if target == OrderStatus.CANCELLED and not (reason or "").strip():
        raise ValidationError({"reason": ["Le motif est obligatoire pour un retour ou une annulation."]})

    now = timezone.now()
    occurred_at = occurred_at or now
    current = Order.objects.get(pk=order.pk).status
    moves_forward = target == OrderStatus.CANCELLED or _RANK.get(target, -1) > _RANK.get(current, 99)
    if target and target != current and moves_forward:
        # Étapes sautées (ex. « en route » sur une commande encore en attente, livraison directe) :
        # la commande passe par chaque statut intermédiaire, pour un historique complet.
        if target != OrderStatus.CANCELLED:
            for step in (OrderStatus.PREPARING, OrderStatus.SHIPPED):
                if _RANK[current] < _RANK[step] < _RANK[target]:
                    change_order_status(
                        order=order,
                        to_status=step,
                        user=user,
                        note="Étape déduite du suivi",
                        via_shipment=True,
                    )
        change_order_status(
            order=order,
            to_status=target,
            user=user,
            note=note or ShipmentStatus(status).label,
            reason=reason,
            via_shipment=True,
            request=request,
        )

    fields = ["status", "updated_at"]
    shipment.status = status
    if target == OrderStatus.SHIPPED and shipment.shipped_at is None:
        shipment.shipped_at = occurred_at
        fields.append("shipped_at")
    if status == ShipmentStatus.FAILED_ATTEMPT:
        shipment.delivery_attempts += 1
        fields.append("delivery_attempts")
    if status == ShipmentStatus.DELIVERED:
        shipment.delivered_at = occurred_at
        shipment.received_by = (received_by or "").strip()[:160]
        fields += ["delivered_at", "received_by"]
        if shipment.shipped_at is None:
            shipment.shipped_at = occurred_at
            fields.append("shipped_at")
    shipment.save(update_fields=fields)
    event = ShipmentEvent.objects.create(
        shipment=shipment,
        status=status,
        occurred_at=occurred_at,
        location=(location or "").strip()[:160],
        note=((reason if target == OrderStatus.CANCELLED else note) or "").strip()[:255],
        source=source,
        created_by=user,
    )
    log_action(
        actor=user,
        action="shipment.event",
        obj=order,
        changes={"shipment_status": [None, status], "location": [None, event.location]},
        request=request,
    )
    return event
