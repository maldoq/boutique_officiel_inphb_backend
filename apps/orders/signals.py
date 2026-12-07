"""Signaux des commandes.

Émis APRÈS validation de la transaction (on_commit) : les notifications (étape 16) s'y abonnent sans
que `orders` dépende d'elles.

- `order_created` : argument order.
- `order_status_changed` : arguments order, from_status, to_status (préparation, prête, retirée,
  annulée — « Notification lorsque la commande est prête », cahier des charges §7.4).
"""

from django.dispatch import Signal

order_created = Signal()
order_status_changed = Signal()
