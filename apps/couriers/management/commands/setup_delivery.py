"""Zones de livraison et lieux de remise de départ (idempotent ; frais et lieux à ajuster dans l'admin).

python manage.py setup_delivery            # zones + lieux + rôle Livreur
python manage.py setup_delivery --demo     # + 3 livreurs de démonstration (mot de passe affiché)
"""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.accounts.capabilities import LIVREUR
from apps.accounts.management.commands.setup_roles import DEMO_PASSWORD
from apps.couriers.models import Courier
from apps.orders.choices import ZoneKind
from apps.orders.models import CampusPlace, DeliveryZone

ZONES = [
    # code, nom, type, description, frais, délai min, délai max, lieux de remise
    (
        "CAMPUS-CENTRE",
        "Campus INP-HB — Centre",
        ZoneKind.CAMPUS,
        "Site Centre : résidences, amphis, administration",
        500,
        0,
        1,
        [
            "Bibliothèque centrale",
            "Restaurant universitaire",
            "Hall de l'administration",
            "Amphithéâtre principal",
        ],
    ),
    (
        "CAMPUS-NORD",
        "Campus INP-HB — Nord",
        ZoneKind.CAMPUS,
        "Site Nord : résidences et écoles",
        500,
        0,
        1,
        ["Entrée principale INP-HB Nord", "Restaurant INP-HB Nord"],
    ),
    (
        "CAMPUS-SUD",
        "Campus INP-HB — Sud",
        ZoneKind.CAMPUS,
        "Site Sud : résidences et écoles",
        500,
        0,
        1,
        ["Entrée principale INP-HB Sud", "Restaurant INP-HB Sud"],
    ),
    (
        "YAMOUSSOUKRO",
        "Yamoussoukro (ville)",
        ZoneKind.NATIONAL,
        "Hors campus, dans Yamoussoukro",
        1000,
        0,
        1,
        [],
    ),
    ("ABIDJAN", "Abidjan", ZoneKind.NATIONAL, "Toutes communes d'Abidjan", 2500, 1, 3, []),
    ("INTERIEUR", "Intérieur du pays", ZoneKind.NATIONAL, "Autres villes de Côte d'Ivoire", 3500, 2, 5, []),
]

DEMO_COURIERS = [
    (
        "koffi.livreur@exemple.ci",
        "Koffi",
        "N'Guessan",
        "0700000101",
        "internal",
        "student",
        "bike",
        ["CAMPUS-CENTRE"],
    ),
    ("awa.livreur@exemple.ci", "Awa", "Traoré", "0700000102", "internal", "agent", "foot", []),
    (
        "express.livreur@exemple.ci",
        "Moussa",
        "Diallo",
        "0700000103",
        "external",
        "company",
        "motorbike",
        ["ABIDJAN", "INTERIEUR", "YAMOUSSOUKRO"],
    ),
]
# Compte de démonstration du personnel qui répartit les livraisons (rôle Gestionnaire commandes).
DEMO_DISPATCHER = ("dispatch.livraisons@exemple.ci", "Fatou", "Bamba", "GESTIONNAIRE_COMMANDES")


class Command(BaseCommand):
    help = "Crée les zones de livraison (campus / national), les lieux de remise et le rôle Livreur."

    def add_arguments(self, parser):
        parser.add_argument("--demo", action="store_true", help="Ajoute 3 livreurs de démonstration.")

    def handle(self, *args, **options):
        Group.objects.get_or_create(name=LIVREUR)
        for position, (code, name, kind, description, fee, dmin, dmax, places) in enumerate(ZONES):
            zone, created = DeliveryZone.objects.get_or_create(
                code=code,
                defaults={
                    "name": name,
                    "kind": kind,
                    "description": description,
                    "fee_xof": fee,
                    "min_days": dmin,
                    "max_days": dmax,
                    "position": position,
                },
            )
            for index, place in enumerate(places):
                CampusPlace.objects.get_or_create(zone=zone, name=place, defaults={"position": index})
            self.stdout.write(
                f"  {'créée' if created else 'présente':<9} {zone.name} ({zone.get_kind_display()})"
            )
        if options["demo"]:
            self._demo()
        self.stdout.write(self.style.SUCCESS("Livraison prête : ouvrez-la dans Administration › Livraisons."))

    def _demo(self):
        User = get_user_model()
        group = Group.objects.get(name=LIVREUR)
        email, first, last, role = DEMO_DISPATCHER
        staff, created = User.objects.get_or_create(
            email=email, defaults={"first_name": first, "last_name": last, "is_staff": True}
        )
        if created:
            staff.set_password(DEMO_PASSWORD)
            staff.save()
        staff.groups.add(Group.objects.get_or_create(name=role)[0])
        self.stdout.write(f"  personnel {email} ({role})")
        today = timezone.localdate()
        for email, first, last, phone, kind, profile, vehicle, zones in DEMO_COURIERS:
            user, created = User.objects.get_or_create(
                email=email,
                defaults={"first_name": first, "last_name": last, "phone": phone, "is_staff": True},
            )
            if created:
                user.set_password(DEMO_PASSWORD)
                user.save()
            user.groups.add(group)
            courier, _ = Courier.objects.get_or_create(
                user=user,
                defaults={
                    "kind": kind,
                    "profile_type": profile,
                    "company_name": "Express Ivoire Livraison" if profile == "company" else "",
                    "phone": phone,
                    "vehicle": vehicle,
                    "active_from": today if kind == "external" else None,
                    "active_until": today + timedelta(days=90) if kind == "external" else None,
                },
            )
            courier.zones.set(DeliveryZone.objects.filter(code__in=zones))
            self.stdout.write(f"  livreur   {email} ({courier.get_kind_display()})")
        self.stdout.write(f"  Mot de passe des comptes de démonstration : {DEMO_PASSWORD}")
