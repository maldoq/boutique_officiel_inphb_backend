"""Livreurs : comptes, disponibilité, file d'attente, prises en charge et répartition intelligente.

File d'attente = livraisons dont la commande est « Prête » et qu'aucun livreur n'a prises. Un livreur
la voit filtrée sur son type (campus / national) et ses zones. Il prend une commande (claim) ;
l'administration peut aussi la confier (assign) ou lancer la répartition automatique (dispatch).

Répartition : pour chaque livraison (la plus ancienne d'abord), les livreurs éligibles — profil activé,
dans sa période, en service, du bon type, couvrant la zone, sous sa capacité — sont classés par un
score expliqué sur 100 : charge libre (30), tournée groupée — même bâtiment ou lieu (35) ou même
zone (15) —, spécialiste de la zone (10), équité du jour (10), temps depuis la dernière course (5).
"""

import secrets
from dataclasses import dataclass, field

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import transaction
from django.db.models import Count, Exists, Max, OuterRef, Q
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.accounts.capabilities import LIVREUR
from apps.audit.services import log_action
from apps.core.exceptions import BusinessError, ConflictError
from apps.core.models import SiteSettings
from apps.orders import delivery
from apps.orders.choices import SHIPMENT_FINAL, FulfillmentMethod, OrderStatus, ShipmentStatus, ZoneKind
from apps.orders.models import Order, Shipment
from apps.orders.services import normalize_pickup_code

from .models import (
    INTERNAL_PROFILES,
    AssignmentMode,
    Courier,
    CourierAssignment,
    CourierKind,
    CourierProfileType,
)

User = get_user_model()

KIND_FOR_ZONE = {ZoneKind.CAMPUS: CourierKind.INTERNAL, ZoneKind.NATIONAL: CourierKind.EXTERNAL}


class CourierUnavailable(ConflictError):
    code = "courier_unavailable"


class AlreadyAssigned(ConflictError):
    code = "already_assigned"


class NotInQueue(ConflictError):
    code = "not_in_queue"


class PermissionDeniedError(BusinessError):
    status_code, code = 403, "permission_denied"


class InvalidDeliveryCode(BusinessError):
    status_code, code = 400, "invalid_delivery_code"


class NotYourDelivery(PermissionDeniedError):
    code = "not_your_delivery"


# --- Comptes livreurs --------------------------------------------------------------------------


def _check_profile(kind: str, profile_type: str, company_name: str = "") -> None:
    if kind == CourierKind.INTERNAL and profile_type not in INTERNAL_PROFILES:
        raise ValidationError({"profile_type": ["Un livreur interne est un(e) étudiant(e) ou un agent."]})
    if kind == CourierKind.EXTERNAL and profile_type in INTERNAL_PROFILES:
        raise ValidationError(
            {"profile_type": ["Un livreur externe est un coursier indépendant ou une société."]}
        )
    if profile_type == CourierProfileType.COMPANY and not (company_name or "").strip():
        raise ValidationError({"company_name": ["Indiquez le nom de la société de livraison."]})


def _check_zones(kind: str, zones) -> None:
    expected = ZoneKind.CAMPUS if kind == CourierKind.INTERNAL else ZoneKind.NATIONAL
    wrong = [zone.name for zone in zones if zone.kind != expected]
    if wrong:
        label = "du campus" if expected == ZoneKind.CAMPUS else "hors campus"
        raise ValidationError(
            {"zones": [f"Ce livreur ne couvre que des zones {label} : {', '.join(wrong)}."]}
        )


def generate_temporary_password() -> str:
    return f"Liv-{secrets.token_urlsafe(9)}"


@transaction.atomic
def create_courier(*, data: dict, user, request=None) -> tuple[Courier, str]:
    """Crée le compte (rôle LIVREUR, mot de passe temporaire à changer) et le profil livreur."""
    email = data["email"].strip().lower()
    if User.objects.filter(email__iexact=email).exists():
        raise ValidationError({"email": ["Un compte existe déjà avec cette adresse e-mail."]})
    _check_profile(data["kind"], data["profile_type"], data.get("company_name", ""))
    zones = list(data.get("zones") or [])
    _check_zones(data["kind"], zones)
    password = generate_temporary_password()
    account = User(
        email=email,
        first_name=data["first_name"],
        last_name=data["last_name"],
        phone=data["phone"],
        is_staff=True,
        must_change_password=True,
    )
    account.set_password(password)
    account.save()
    account.groups.add(Group.objects.get_or_create(name=LIVREUR)[0])
    courier = Courier.objects.create(
        user=account,
        kind=data["kind"],
        profile_type=data["profile_type"],
        company_name=data.get("company_name", ""),
        student_number=data.get("student_number", ""),
        phone=data["phone"],
        vehicle=data["vehicle"],
        max_active_deliveries=data.get("max_active_deliveries", 3),
        is_active=data.get("is_active", True),
        active_from=data.get("active_from"),
        active_until=data.get("active_until"),
        notes=data.get("notes", ""),
    )
    courier.zones.set(zones)
    log_action(
        actor=user,
        action="courier.create",
        obj=courier,
        changes={"email": [None, email], "kind": [None, courier.kind]},
        request=request,
    )
    return courier, password


COURIER_FIELDS = (
    "profile_type",
    "company_name",
    "student_number",
    "phone",
    "vehicle",
    "max_active_deliveries",
    "is_active",
    "active_from",
    "active_until",
    "notes",
)


@transaction.atomic
def update_courier(*, courier: Courier, data: dict, user, request=None) -> Courier:
    courier = Courier.objects.select_for_update(of=("self",)).select_related("user").get(pk=courier.pk)
    changes = {}
    for name in ("first_name", "last_name"):
        if name in data and getattr(courier.user, name) != data[name]:
            changes[name] = [getattr(courier.user, name), data[name]]
            setattr(courier.user, name, data[name])
    for name in COURIER_FIELDS:
        if name in data and getattr(courier, name) != data[name]:
            changes[name] = [str(getattr(courier, name)), str(data[name])]
            setattr(courier, name, data[name])
    _check_profile(courier.kind, courier.profile_type, courier.company_name)
    if courier.active_from and courier.active_until and courier.active_until < courier.active_from:
        raise ValidationError({"active_until": ["La fin de mission précède son début."]})
    if "zones" in data:
        zones = list(data["zones"])
        _check_zones(courier.kind, zones)
        before = sorted(courier.zones.values_list("pk", flat=True))
        after = sorted(zone.pk for zone in zones)
        if before != after:
            courier.zones.set(zones)
            changes["zones"] = [before, after]
    if not courier.is_active and courier.is_available:
        courier.is_available, courier.available_since = False, None  # profil désactivé : hors service
    if "phone" in data:
        courier.user.phone = courier.phone if courier.phone else courier.user.phone
    courier.user.save()
    courier.save()
    if changes:
        log_action(actor=user, action="courier.update", obj=courier, changes=changes, request=request)
    return courier


@transaction.atomic
def reset_courier_password(*, courier: Courier, user, request=None) -> str:
    password = generate_temporary_password()
    account = courier.user
    account.set_password(password)
    account.must_change_password = True
    account.save(update_fields=["password", "must_change_password", "updated_at"])
    log_action(actor=user, action="courier.password_reset", obj=courier, request=request)
    return password


def check_can_work(courier: Courier) -> None:
    if not courier.is_active:
        raise PermissionDeniedError(
            "Votre profil livreur est désactivé : contactez la Boutique.", code="courier_inactive"
        )
    if courier.period_state == "upcoming":
        raise PermissionDeniedError(
            f"Votre mission commence le {courier.active_from:%d/%m/%Y}.", code="courier_not_started"
        )
    if courier.period_state == "expired":
        raise PermissionDeniedError(
            f"Votre mission s'est terminée le {courier.active_until:%d/%m/%Y}.", code="courier_expired"
        )


@transaction.atomic
def set_availability(*, courier: Courier, available: bool, request=None) -> Courier:
    """Le livreur se déclare en service (ou non) ; en service, la répartition automatique le sollicite."""
    if available:
        check_can_work(courier)
    courier = Courier.objects.select_for_update().get(pk=courier.pk)
    if courier.is_available != available:
        courier.is_available = available
        courier.available_since = timezone.now() if available else None
        courier.save(update_fields=["is_available", "available_since", "updated_at"])
        log_action(
            actor=courier.user,
            action="courier.availability",
            obj=courier,
            changes={"is_available": [not available, available]},
            request=request,
        )
    if available and SiteSettings.load().auto_dispatch_enabled:
        transaction.on_commit(lambda: dispatch_queue(user=None, mode=AssignmentMode.AUTO))
    return courier


# --- File d'attente et éligibilité --------------------------------------------------------------


def delivery_shipments():
    return Shipment.objects.filter(order__fulfillment_method=FulfillmentMethod.DELIVERY).select_related(
        "order", "zone", "campus_place"
    )


def queue_queryset():
    """Livraisons prêtes sans livreur, la plus ancienne d'abord (premier prêt, premier servi)."""
    return (
        delivery_shipments()
        .filter(order__status=OrderStatus.READY_FOR_PICKUP)
        .exclude(Exists(CourierAssignment.objects.current().filter(shipment=OuterRef("pk"))))
        .order_by("order__ready_at", "order__created_at")
    )


def courier_queue(courier: Courier):
    """File vue par un livreur : son type de zone et ses zones (toutes si aucune n'est précisée)."""
    zone_kind = ZoneKind.CAMPUS if courier.kind == CourierKind.INTERNAL else ZoneKind.NATIONAL
    queryset = queue_queryset().filter(zone__kind=zone_kind)
    zone_ids = list(courier.zones.values_list("pk", flat=True))
    if zone_ids:
        queryset = queryset.filter(zone_id__in=zone_ids)
    return queryset


def open_loads() -> dict[int, int]:
    rows = CourierAssignment.objects.open().values("courier_id").annotate(n=Count("id"))
    return {row["courier_id"]: row["n"] for row in rows}


def _covers(courier: Courier, shipment: Shipment, zone_ids: set[int]) -> bool:
    if shipment.zone is None:
        return False
    if KIND_FOR_ZONE.get(shipment.zone.kind) != courier.kind:
        return False
    return not zone_ids or shipment.zone_id in zone_ids


def _room_block(room_code: str) -> str:
    """Bâtiment d'une chambre : « G » pour G72, « B » pour B-104 (sert à grouper les tournées)."""
    letters = ""
    for char in room_code or "":
        if not char.isalpha():
            break
        letters += char
    return letters


@dataclass
class Candidate:
    courier: Courier
    score: float
    load: int
    reasons: list[str] = field(default_factory=list)


@dataclass
class DispatchContext:
    """État partagé pendant une répartition : charges et tournées mises à jour à chaque affectation."""

    couriers: list[Courier]
    loads: dict[int, int]
    zones: dict[int, set[int]]
    today_counts: dict[int, int]
    last_assigned: dict[int, object]
    open_spots: dict[int, list[tuple]]

    @classmethod
    def build(cls, *, available_only: bool = True):
        today = timezone.localdate()
        couriers = [
            courier
            for courier in Courier.objects.filter(is_active=True, user__is_active=True)
            .select_related("user")
            .prefetch_related("zones")
            if courier.in_active_period(today) and (courier.is_available or not available_only)
        ]
        today_counts = {
            row["courier_id"]: row["n"]
            for row in CourierAssignment.objects.current()
            .filter(assigned_at__date=today)
            .values("courier_id")
            .annotate(n=Count("id"))
        }
        last_assigned = {}
        for row in (
            CourierAssignment.objects.values("courier_id").order_by().annotate(last=Max("assigned_at"))
        ):
            last_assigned[row["courier_id"]] = row["last"]
        open_spots: dict[int, list[tuple]] = {}
        for assignment in CourierAssignment.objects.open().select_related("shipment"):
            shipment = assignment.shipment
            open_spots.setdefault(assignment.courier_id, []).append(
                (shipment.zone_id, shipment.campus_place_id, _room_block(shipment.room_code), shipment.city)
            )
        return cls(
            couriers=couriers,
            loads=open_loads(),
            zones={courier.pk: {zone.pk for zone in courier.zones.all()} for courier in couriers},
            today_counts=today_counts,
            last_assigned=last_assigned,
            open_spots=open_spots,
        )

    def candidates(self, shipment: Shipment) -> list[Candidate]:
        now = timezone.now()
        result = []
        max_today = max(self.today_counts.values(), default=0)
        for courier in self.couriers:
            zone_ids = self.zones[courier.pk]
            if not _covers(courier, shipment, zone_ids):
                continue
            load = self.loads.get(courier.pk, 0)
            if load >= courier.max_active_deliveries:
                continue
            reasons, score = [], 0.0
            free = 1 - load / courier.max_active_deliveries
            score += 30 * free
            reasons.append("libre" if load == 0 else f"{load}/{courier.max_active_deliveries} en cours")
            spots = self.open_spots.get(courier.pk, [])
            block = _room_block(shipment.room_code)
            if any(spot[1] and spot[1] == shipment.campus_place_id for spot in spots) or any(
                block and spot[2] == block for spot in spots
            ):
                score += 35
                reasons.append("même bâtiment / lieu que sa tournée")
            elif any(spot[0] == shipment.zone_id for spot in spots):
                score += 15
                reasons.append("déjà en tournée dans cette zone")
            if zone_ids and shipment.zone_id in zone_ids:
                score += 10
                reasons.append("spécialiste de la zone")
            done_today = self.today_counts.get(courier.pk, 0)
            if max_today:
                score += 10 * (1 - done_today / max_today)
            if done_today == 0:
                reasons.append("aucune course aujourd'hui")
            last = self.last_assigned.get(courier.pk)
            idle_minutes = (now - last).total_seconds() / 60 if last else 240
            score += 5 * min(idle_minutes, 240) / 240
            result.append(Candidate(courier=courier, score=round(score, 1), load=load, reasons=reasons))
        result.sort(key=lambda c: (-c.score, c.load, c.courier.pk))
        return result

    def record(self, courier: Courier, shipment: Shipment) -> None:
        self.loads[courier.pk] = self.loads.get(courier.pk, 0) + 1
        self.today_counts[courier.pk] = self.today_counts.get(courier.pk, 0) + 1
        self.last_assigned[courier.pk] = timezone.now()
        self.open_spots.setdefault(courier.pk, []).append(
            (shipment.zone_id, shipment.campus_place_id, _room_block(shipment.room_code), shipment.city)
        )


def suggestions(shipment: Shipment, *, limit: int = 5, available_only: bool = True) -> list[Candidate]:
    return DispatchContext.build(available_only=available_only).candidates(shipment)[:limit]


# --- Prises en charge ---------------------------------------------------------------------------


def _carrier_label(courier: Courier) -> str:
    if courier.kind == CourierKind.INTERNAL:
        return "Livreur interne INP-HB"
    return courier.company_name or "Coursier partenaire"


def current_assignment(shipment: Shipment) -> CourierAssignment | None:
    return CourierAssignment.objects.current().filter(shipment=shipment).select_related("courier").first()


@transaction.atomic
def assign(
    *,
    shipment: Shipment,
    courier: Courier,
    mode: str,
    user,
    score: float | None = None,
    force: bool = False,
    request=None,
) -> CourierAssignment:
    """Confie une livraison prête à un livreur (verrouillée : deux livreurs ne prennent pas la même)."""
    shipment = (
        Shipment.objects.select_for_update(of=("self",)).select_related("order", "zone").get(pk=shipment.pk)
    )
    order = shipment.order
    if order.status != OrderStatus.READY_FOR_PICKUP or shipment.status in SHIPMENT_FINAL:
        raise NotInQueue("Cette commande n'est plus dans la file d'attente des livreurs.")
    if CourierAssignment.objects.current().filter(shipment=shipment).exists():
        raise AlreadyAssigned("Cette commande a déjà été prise par un livreur.")
    courier = Courier.objects.select_for_update(of=("self",)).select_related("user").get(pk=courier.pk)
    if not courier.can_work:
        raise CourierUnavailable("Ce livreur n'est pas actif (profil désactivé ou hors période de mission).")
    zone_ids = set(courier.zones.values_list("pk", flat=True))
    if not _covers(courier, shipment, zone_ids):
        raise CourierUnavailable("Ce livreur ne dessert pas la zone de cette commande.")
    load = CourierAssignment.objects.open().filter(courier=courier).count()
    if load >= courier.max_active_deliveries and not force:
        raise CourierUnavailable(
            f"{courier} a déjà {load} livraison(s) en cours (maximum {courier.max_active_deliveries})."
        )
    assignment = CourierAssignment.objects.create(
        shipment=shipment,
        courier=courier,
        mode=mode,
        assigned_at=timezone.now(),
        assigned_by=user if mode != AssignmentMode.CLAIMED else None,
        score=score,
    )
    shipment.courier_name = courier.full_name
    shipment.courier_phone = courier.phone
    shipment.carrier = _carrier_label(courier)
    shipment.save(update_fields=["courier_name", "courier_phone", "carrier", "updated_at"])
    delivery.add_shipment_event(
        order=order,
        status=ShipmentStatus.ASSIGNED,
        user=user or courier.user,
        note=f"Pris en charge par {courier.full_name}",
        source="carrier"
        if mode == AssignmentMode.CLAIMED
        else ("system" if mode == AssignmentMode.AUTO else "staff"),
        request=request,
    )
    log_action(
        actor=user or courier.user,
        action="delivery.assign",
        obj=order,
        changes={"courier": [None, courier.full_name], "mode": [None, mode]},
        request=request,
    )
    return assignment


@transaction.atomic
def release(*, shipment: Shipment, reason: str, user, request=None) -> None:
    """Remet la livraison dans la file (avant que le colis ait quitté la Boutique)."""
    reason = (reason or "").strip()[:255]
    if not reason:
        raise ValidationError({"reason": ["Le motif est obligatoire."]})
    shipment = Shipment.objects.select_for_update(of=("self",)).select_related("order").get(pk=shipment.pk)
    assignment = CourierAssignment.objects.open().filter(shipment=shipment).select_for_update().first()
    if assignment is None:
        raise NotInQueue("Aucun livreur n'a cette commande en charge.")
    if shipment.order.status != OrderStatus.READY_FOR_PICKUP:
        raise ConflictError(
            "Le colis a déjà quitté la Boutique : réaffectez-le ou déclarez un retour.",
            code="already_picked_up",
        )
    _close(assignment, reason=reason)
    shipment.courier_name = shipment.courier_phone = shipment.carrier = ""
    shipment.save(update_fields=["courier_name", "courier_phone", "carrier", "updated_at"])
    delivery.add_shipment_event(
        order=shipment.order,
        status=ShipmentStatus.READY,
        user=user,
        note=f"Remise dans la file : {reason}"[:255],
        request=request,
    )
    log_action(
        actor=user,
        action="delivery.release",
        obj=shipment.order,
        changes={"courier": [assignment.courier.full_name, None], "reason": [None, reason]},
        request=request,
    )


def _close(assignment: CourierAssignment, *, reason: str) -> None:
    assignment.released_at = timezone.now()
    assignment.release_reason = reason
    assignment.save(update_fields=["released_at", "release_reason", "updated_at"])


@transaction.atomic
def reassign(*, shipment: Shipment, courier: Courier, reason: str, user, request=None) -> CourierAssignment:
    """Change de livreur, y compris en cours de route (le colis passe de main en main)."""
    reason = (reason or "").strip()[:255] or "Réaffectation par la Boutique"
    shipment = (
        Shipment.objects.select_for_update(of=("self",)).select_related("order", "zone").get(pk=shipment.pk)
    )
    if shipment.status in SHIPMENT_FINAL:
        raise ConflictError("Cette livraison est terminée.", code="shipment_closed")
    previous = CourierAssignment.objects.open().filter(shipment=shipment).select_related("courier").first()
    if previous is None:
        return assign(
            shipment=shipment, courier=courier, mode=AssignmentMode.ASSIGNED, user=user, request=request
        )
    if previous.courier_id == courier.pk:
        return previous
    if not courier.can_work:
        raise CourierUnavailable("Ce livreur n'est pas actif (profil désactivé ou hors période de mission).")
    if not _covers(courier, shipment, set(courier.zones.values_list("pk", flat=True))):
        raise CourierUnavailable("Ce livreur ne dessert pas la zone de cette commande.")
    _close(previous, reason=reason)
    assignment = CourierAssignment.objects.create(
        shipment=shipment,
        courier=courier,
        mode=AssignmentMode.ASSIGNED,
        assigned_at=timezone.now(),
        assigned_by=user,
        picked_up_at=previous.picked_up_at,
    )
    shipment.courier_name, shipment.courier_phone = courier.full_name, courier.phone
    shipment.carrier = _carrier_label(courier)
    shipment.save(update_fields=["courier_name", "courier_phone", "carrier", "updated_at"])
    if shipment.order.status == OrderStatus.READY_FOR_PICKUP:
        delivery.add_shipment_event(
            order=shipment.order,
            status=ShipmentStatus.ASSIGNED,
            user=user,
            note=f"Confiée à {courier.full_name} ({reason})"[:255],
            request=request,
        )
    log_action(
        actor=user,
        action="delivery.reassign",
        obj=shipment.order,
        changes={"courier": [previous.courier.full_name, courier.full_name], "reason": [None, reason]},
        request=request,
    )
    return assignment


@dataclass
class DispatchResult:
    assigned: list[CourierAssignment] = field(default_factory=list)
    waiting: list[Shipment] = field(default_factory=list)


def dispatch_queue(*, user, mode: str = AssignmentMode.AUTO, request=None) -> DispatchResult:
    """Répartit toute la file : la plus ancienne commande d'abord, au meilleur livreur disponible."""
    result = DispatchResult()
    context = DispatchContext.build(available_only=True)
    for shipment in list(queue_queryset()):
        candidates = context.candidates(shipment)
        if not candidates:
            result.waiting.append(shipment)
            continue
        best = candidates[0]
        try:
            assignment = assign(
                shipment=shipment,
                courier=best.courier,
                mode=mode,
                user=user,
                score=best.score,
                request=request,
            )
        except (AlreadyAssigned, NotInQueue, CourierUnavailable):
            continue  # pris entre-temps (livreur plus rapide) : on passe au suivant
        context.record(best.courier, shipment)
        result.assigned.append(assignment)
    return result


# --- Actions du livreur -------------------------------------------------------------------------


def _own_assignment(courier: Courier, shipment: Shipment) -> CourierAssignment:
    assignment = CourierAssignment.objects.open().filter(shipment=shipment, courier=courier).first()
    if assignment is None:
        raise NotYourDelivery("Cette livraison ne vous est pas confiée.")
    return assignment


@transaction.atomic
def claim(*, courier: Courier, shipment: Shipment, request=None) -> CourierAssignment:
    check_can_work(courier)
    if not courier_queue(courier).filter(pk=shipment.pk).exists():
        if CourierAssignment.objects.current().filter(shipment=shipment).exists():
            raise AlreadyAssigned("Trop tard : un autre livreur vient de prendre cette commande.")
        raise NotInQueue("Cette commande n'est pas dans votre file d'attente.")
    return assign(
        shipment=shipment, courier=courier, mode=AssignmentMode.CLAIMED, user=courier.user, request=request
    )


@transaction.atomic
def courier_step(
    *,
    courier: Courier,
    shipment: Shipment,
    step: str,
    note: str = "",
    code: str = "",
    received_by: str = "",
    request=None,
) -> CourierAssignment:
    """Étapes déclarées par le livreur : récupéré, en route, livré (avec le code du client), échec."""
    check_can_work(courier)
    assignment = _own_assignment(courier, shipment)
    order = shipment.order
    if step == "pickup":
        if order.status != OrderStatus.READY_FOR_PICKUP:
            raise ConflictError("Le colis a déjà été récupéré.", code="already_picked_up")
        status, note = ShipmentStatus.HANDED_TO_CARRIER, note or f"Colis récupéré par {courier.full_name}"
    elif step == "start":
        status, note = ShipmentStatus.OUT_FOR_DELIVERY, note or "Le livreur est en route"
    elif step == "deliver":
        if normalize_pickup_code(code) != order.pickup_code:
            raise InvalidDeliveryCode(
                "Code incorrect : demandez au client le code reçu à la commande.",
                details={"code": ["Code de livraison incorrect."]},
            )
        status = ShipmentStatus.DELIVERED
    elif step == "fail":
        if not (note or "").strip():
            raise ValidationError({"note": ["Expliquez pourquoi la livraison a échoué."]})
        status = ShipmentStatus.FAILED_ATTEMPT
    else:
        raise ValidationError({"step": ["Étape inconnue."]})
    if step in ("start", "deliver", "fail") and order.status == OrderStatus.READY_FOR_PICKUP:
        # Le colis n'était pas déclaré récupéré : on l'enregistre d'abord (historique complet).
        delivery.add_shipment_event(
            order=order,
            status=ShipmentStatus.HANDED_TO_CARRIER,
            user=courier.user,
            note=f"Colis récupéré par {courier.full_name}",
            source="carrier",
            request=request,
        )
        assignment.picked_up_at = assignment.picked_up_at or timezone.now()
    delivery.add_shipment_event(
        order=order,
        status=status,
        user=courier.user,
        note=note,
        received_by=received_by
        or (f"{order.customer_first_name} {order.customer_last_name}" if step == "deliver" else ""),
        location=shipment.room_code
        or (shipment.campus_place.name if shipment.campus_place else shipment.city),
        source="carrier",
        request=request,
    )
    fields = ["updated_at"]
    if step == "pickup":
        assignment.picked_up_at = timezone.now()
        fields.append("picked_up_at")
    elif assignment.picked_up_at:
        fields.append("picked_up_at")
    if step == "deliver":
        assignment.completed_at = timezone.now()
        fields.append("completed_at")
    assignment.save(update_fields=fields)
    return assignment


# --- Synchronisation avec la commande (signal order_status_changed) ----------------------------


def on_order_status_changed(*, order: Order, to_status: str) -> None:
    if order.fulfillment_method != FulfillmentMethod.DELIVERY:
        return
    if to_status == OrderStatus.DELIVERED:
        CourierAssignment.objects.open().filter(shipment__order=order).update(
            completed_at=timezone.now(), updated_at=timezone.now()
        )
    elif to_status == OrderStatus.CANCELLED:
        CourierAssignment.objects.open().filter(shipment__order=order).update(
            released_at=timezone.now(), release_reason="Commande annulée", updated_at=timezone.now()
        )
    elif to_status == OrderStatus.READY_FOR_PICKUP and SiteSettings.load().auto_dispatch_enabled:
        dispatch_queue(user=None, mode=AssignmentMode.AUTO)


# --- Tableau de bord --------------------------------------------------------------------------


def courier_stats(courier_ids=None) -> dict[int, dict]:
    today = timezone.localdate()
    queryset = CourierAssignment.objects.current()
    if courier_ids is not None:
        queryset = queryset.filter(courier_id__in=courier_ids)
    rows = queryset.values("courier_id").annotate(
        open=Count("id", filter=Q(completed_at__isnull=True)),
        delivered_today=Count("id", filter=Q(completed_at__date=today)),
        delivered_total=Count("id", filter=Q(completed_at__isnull=False)),
    )
    return {row["courier_id"]: row for row in rows}
