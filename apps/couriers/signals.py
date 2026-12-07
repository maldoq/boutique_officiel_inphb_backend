"""Prises en charge synchronisées avec la commande (après validation de la transaction)."""

import logging

from django.db import transaction

logger = logging.getLogger(__name__)


def sync_assignments(sender, order, from_status, to_status, **kwargs):
    from .services import on_order_status_changed

    try:
        with transaction.atomic():
            on_order_status_changed(order=order, to_status=to_status)
    except Exception:  # la répartition ne doit jamais faire échouer un changement de statut validé
        logger.exception("Synchronisation des livreurs impossible pour %s", order.public_reference)
