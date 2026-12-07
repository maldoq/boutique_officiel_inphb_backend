"""Signaux du stock (écoutés par d'autres applications sans dépendance inverse)."""

from django.dispatch import Signal

# Envoyé (après validation de la transaction) quand une variante passe sous son seuil ou en rupture.
# Arguments : variant, before (stock avant), after (stock après), level ("low" ou "out").
stock_level_crossed = Signal()
