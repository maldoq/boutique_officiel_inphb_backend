"""Libellés français du journal : modules, actions et champs affichés dans l'administration."""

DOMAIN_LABELS: dict[str, str] = {
    "order": "Commandes",
    "shipment": "Livraisons",
    "delivery": "Livraisons",
    "delivery_zone": "Livraisons",
    "courier": "Livreurs",
    "product": "Catalogue",
    "variant": "Catalogue",
    "category": "Catalogue",
    "stock": "Stocks",
    "box": "Boxes et QR codes",
    "qr": "Boxes et QR codes",
    "review": "Avis clients",
    "pickup_point": "Paramètres",
    "settings": "Paramètres",
    "staff": "Personnel",
    "user": "Comptes et connexions",
    "group": "Personnel",
    "export": "Exports",
}

ACTION_LABELS: dict[str, str] = {
    "order.status_change": "A changé le statut de la commande",
    "order.note_update": "A modifié la note interne",
    "shipment.update": "A modifié l'expédition",
    "shipment.event": "A ajouté une étape de livraison",
    "delivery.assign": "A confié la livraison à un livreur",
    "delivery.reassign": "A changé le livreur",
    "delivery.release": "A libéré la livraison",
    "delivery.settings": "A modifié les réglages de livraison",
    "delivery_zone.update": "A modifié une zone de livraison",
    "courier.create": "A créé un livreur",
    "courier.update": "A modifié un livreur",
    "courier.password_reset": "A réinitialisé le mot de passe d'un livreur",
    "courier.availability": "A changé sa disponibilité",
    "product.create": "A créé le produit",
    "product.update": "A modifié le produit",
    "product.price_change": "A changé le prix du produit",
    "product.delete": "A supprimé le produit",
    "product.image_add": "A ajouté une photo",
    "product.image_update": "A modifié une photo",
    "product.image_delete": "A supprimé une photo",
    "product.image_reorder": "A réordonné les photos",
    "variant.create": "A créé la variante",
    "variant.update": "A modifié la variante",
    "variant.price_change": "A changé le prix de la variante",
    "variant.delete": "A supprimé la variante",
    "category.create": "A créé la catégorie",
    "category.update": "A modifié la catégorie",
    "category.delete": "A supprimé la catégorie",
    "stock.adjust": "A ajusté le stock",
    "stock.initial": "A saisi le stock initial",
    "box.create": "A créé la box",
    "box.update": "A modifié la box",
    "box.activate": "A activé la box",
    "box.deactivate": "A désactivé la box",
    "box.delete": "A supprimé la box",
    "qr.create": "A créé le QR code",
    "qr.activate": "A réactivé le QR code",
    "qr.deactivate": "A désactivé le QR code",
    "qr.regenerate": "A remplacé le QR code",
    "qr.reassign": "A réaffecté le QR code",
    "review.moderate": "A modéré un avis",
    "pickup_point.create": "A créé un point de retrait",
    "pickup_point.update": "A modifié un point de retrait",
    "settings.update": "A modifié les paramètres",
    "settings.stock_alerts": "A modifié les alertes de stock",
    "staff.create": "A créé un compte du personnel",
    "staff.update": "A modifié un compte du personnel",
    "staff.password_reset": "A réinitialisé un mot de passe",
    "user.create": "A créé un compte",
    "user.update": "A modifié un compte",
    "user.role_change": "A changé les rôles d'un compte",
    "user.password_change": "A changé son mot de passe",
    "user.password_reset": "A réinitialisé un mot de passe",
    "user.login": "S'est connecté(e)",
    "export.orders": "A exporté les commandes",
    "export.products": "A exporté les ventes par produit",
    "export.box_performance": "A exporté la performance des boxes",
    "export.stock_movements": "A exporté les mouvements de stock",
}

# Champs des modèles : leur nom français vient du modèle ; ici, ceux qui n'en sont pas.
FIELD_LABELS: dict[str, str] = {
    "status": "statut",
    "shipment_status": "étape",
    "mode": "attribution",
    "location": "lieu",
    "date_from": "du",
    "date_to": "au",
    "roles": "rôles",
    "filters": "filtres",
    "revoked_sessions": "sessions fermées",
    "replaced_by": "remplacé par",
    "replaces": "remplace",
    "related_product_ids": "produits associés",
    "image": "photo",
    "courier": "livreur",
    "stock_quantity": "stock",
    "reason": "motif",
    "note": "note",
    "product": "destination",
    "must_change_password": "doit changer son mot de passe",
}


def domain_of(action: str) -> str:
    return action.split(".", 1)[0]


def domain_label(action: str) -> str:
    return DOMAIN_LABELS.get(domain_of(action), domain_of(action))


def action_label(action: str) -> str:
    return ACTION_LABELS.get(action, action)


def domains_for(label: str) -> list[str]:
    """Préfixes d'action réunis sous un même module (« Catalogue » → product, variant, category)."""
    return [domain for domain, name in DOMAIN_LABELS.items() if name == label]
