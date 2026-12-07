from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand

from apps.accounts.capabilities import (
    ADMIN_GENERAL,
    GESTIONNAIRE_CATALOGUE,
    GESTIONNAIRE_COMMANDES,
    MARKETING,
    RESPONSABLE_BOUTIQUE,
    ROLES,
    STATS_AUDIT,
)

# Comptes de démonstration (base de développement / recette uniquement), un par rôle du personnel.
# Les livreurs de démonstration sont créés par « setup_delivery --demo ».
DEMO_PASSWORD = "Livreur-Demo-2026"
DEMO_STAFF = [
    ("admin.general@exemple.ci", "Yao", "Kouassi", ADMIN_GENERAL),
    ("responsable.boutique@exemple.ci", "Aminata", "Diallo", RESPONSABLE_BOUTIQUE),
    ("agent.commandes@exemple.ci", "Serge", "Kouadio", GESTIONNAIRE_COMMANDES),
    ("agent.catalogue@exemple.ci", "Mariam", "Ouattara", GESTIONNAIRE_CATALOGUE),
    ("agent.marketing@exemple.ci", "Didier", "Yapi", MARKETING),
    ("agent.stats@exemple.ci", "Clarisse", "N'Dri", STATS_AUDIT),
]


class Command(BaseCommand):
    help = "Crée les groupes de rôles du personnel et des livreurs (idempotent : relançable sans risque)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--demo",
            action="store_true",
            help="Ajoute un compte de démonstration par rôle du personnel (jamais en production).",
        )

    def handle(self, *args, **options):
        for code, role in ROLES.items():
            _, created = Group.objects.get_or_create(name=code)
            state = "créé" if created else "déjà présent"
            self.stdout.write(
                f"  {code:<24} {state:<13} {len(role.capabilities):>2} capacités — {role.label}"
            )
        self.stdout.write(self.style.SUCCESS(f"{len(ROLES)} rôles prêts."))
        if options["demo"]:
            self._demo()

    def _demo(self):
        User = get_user_model()
        for email, first, last, role in DEMO_STAFF:
            user, created = User.objects.get_or_create(
                email=email, defaults={"first_name": first, "last_name": last, "is_staff": True}
            )
            if created:
                user.set_password(DEMO_PASSWORD)
                user.save()
            user.groups.set([Group.objects.get(name=role)])
            self.stdout.write(f"  {'créé' if created else 'présent':<8} {email} ({ROLES[role].label})")
        self.stdout.write(f"  Mot de passe des comptes de démonstration : {DEMO_PASSWORD}")
