from django.db import models


class OrderStatus(models.TextChoices):
    """Statut de traitement de la commande (indépendant du paiement, R03)."""

    PENDING = "pending", "En attente de validation"
    PREPARING = "preparing", "En préparation"
    READY_FOR_PICKUP = "ready_for_pickup", "Prête au retrait"
    COLLECTED = "collected", "Retirée"
    # Livraison (Phase 2) : statuts pilotés par le suivi de l'expédition (Shipment).
    SHIPPED = "shipped", "Expédiée"
    DELIVERED = "delivered", "Livrée"
    CANCELLED = "cancelled", "Annulée"


class PaymentStatus(models.TextChoices):
    """Statut du paiement : « paid » uniquement après une confirmation vérifiée de l'opérateur (R02)."""

    UNPAID = "unpaid", "Non payée"
    PENDING = "pending", "Paiement en cours"
    PAID = "paid", "Payée"
    FAILED = "failed", "Paiement échoué"
    REFUNDED = "refunded", "Remboursée"


class PaymentMethod(models.TextChoices):
    """Moyen de paiement CHOISI par le client à la commande (intention, pas une preuve de paiement).

    Les opérateurs Mobile Money ne sont pas encore connectés (D05) : le choix sert à préparer la remise
    au comptoir et les statistiques. Le statut « payée » reste réservé à une confirmation vérifiée (R02).
    """

    WAVE = "wave", "Wave"
    ORANGE_MONEY = "orange_money", "Orange Money"
    MTN_MOMO = "mtn_momo", "MTN Mobile Money"
    MOOV_MONEY = "moov_money", "Moov Money"
    TRESOR_MONEY = "tresor_money", "Trésor Money (TréMo)"
    ON_PICKUP = "on_pickup", "Paiement au retrait"


MOBILE_MONEY_METHODS = frozenset(
    {
        PaymentMethod.WAVE,
        PaymentMethod.ORANGE_MONEY,
        PaymentMethod.MTN_MOMO,
        PaymentMethod.MOOV_MONEY,
        PaymentMethod.TRESOR_MONEY,
    }
)


class FulfillmentMethod(models.TextChoices):
    CLICK_AND_COLLECT = "click_and_collect", "Retrait en boutique"
    DELIVERY = "delivery", "Livraison"


class CustomerAffiliation(models.TextChoices):
    """Lien du client avec l'INP-HB : ouvre (ou non) la livraison sur le campus, jusqu'en chambre."""

    STUDENT = "student", "Étudiant(e) INP-HB"
    STAFF = "staff", "Personnel INP-HB"
    EXTERNAL = "external", "Externe à l'INP-HB"


INTERNAL_AFFILIATIONS = frozenset({CustomerAffiliation.STUDENT, CustomerAffiliation.STAFF})


class ZoneKind(models.TextChoices):
    """Campus : livreurs internes (étudiants, agents) ; national : livreurs externes, longues distances."""

    CAMPUS = "campus", "Campus INP-HB"
    NATIONAL = "national", "Ville / intérieur du pays"


class ShipmentStatus(models.TextChoices):
    """Étapes du suivi d'une livraison (une ligne d'historique par étape, ShipmentEvent)."""

    PENDING = "pending", "En attente d'expédition"
    PREPARING = "preparing", "Colis en préparation"
    READY = "ready", "Prête, en attente d'un livreur"
    ASSIGNED = "assigned", "Prise en charge par un livreur"
    HANDED_TO_CARRIER = "handed_to_carrier", "Remis au livreur"
    IN_TRANSIT = "in_transit", "En cours d'acheminement"
    OUT_FOR_DELIVERY = "out_for_delivery", "En cours de livraison"
    DELIVERED = "delivered", "Livrée"
    FAILED_ATTEMPT = "failed_attempt", "Tentative de livraison échouée"
    RETURNED = "returned", "Retournée à la Boutique"
    CANCELLED = "cancelled", "Annulée"


# Étapes après lesquelles plus rien ne change.
SHIPMENT_FINAL = frozenset({ShipmentStatus.DELIVERED, ShipmentStatus.RETURNED, ShipmentStatus.CANCELLED})
