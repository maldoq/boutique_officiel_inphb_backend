from django.db import models


class EventType(models.TextChoices):
    """Seul qr_scan est enregistré. Les autres types ne figurent que dans d'anciennes lignes
    (navigation des clients, abandonnée) : « purge_tracking --client-events » les supprime."""

    QR_SCAN = "qr_scan", "Scan de QR code"
    PRODUCT_VIEW = "product_view", "Consultation de produit"
    ADD_TO_CART = "add_to_cart", "Ajout au panier"
    REMOVE_FROM_CART = "remove_from_cart", "Retrait du panier"
    CHECKOUT_STARTED = "checkout_started", "Début de commande"
    ORDER_CREATED = "order_created", "Commande créée"
