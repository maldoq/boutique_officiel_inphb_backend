"""Clients et avis de démonstration (idempotent), pour présenter et tester les avis.

python manage.py load_demo_reviews

Crée 3 comptes clients de démonstration (mot de passe : DEMO_PASSWORD de setup_roles, affiché)
et quelques avis sur les premiers produits actifs du catalogue. Ne jamais lancer en production.
"""

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from apps.accounts.management.commands.setup_roles import DEMO_PASSWORD
from apps.catalog import selectors
from apps.customers.models import CustomerAddress, CustomerProfile
from apps.reviews.models import ProductReview, ReviewStatus

# (e-mail, prénom, nom, profil, civilité, téléphone, adresse principale)
CUSTOMERS = [
    (
        "awa.client@exemple.ci",
        "Awa",
        "Koné",
        "student",
        "mme",
        "+2250701020304",
        {"label": "Ma chambre", "kind": "campus", "room_code": "G72"},
    ),
    (
        "yao.client@exemple.ci",
        "Yao",
        "Kouassi",
        "staff",
        "m",
        "+2250504030201",
        {
            "label": "Maison",
            "kind": "city",
            "city": "Yamoussoukro",
            "district": "Habitat",
            "landmark": "Derrière la pharmacie de l'Habitat",
        },
    ),
    (
        "fatou.client@exemple.ci",
        "Fatou",
        "Diallo",
        "external",
        "mme",
        "+221771234567",
        {
            "label": "Famille",
            "kind": "city",
            "city": "Abidjan",
            "district": "Cocody Angré",
            "landmark": "Face au marché",
        },
    ),
]

# (index du client, note, commentaire) par produit, dans l'ordre du catalogue.
REVIEWS = [
    [
        (0, 5, "Très bonne qualité, je le porte tous les jours sur le campus."),
        (1, 4, "Belle finition. La taille est un peu grande, prenez une taille en dessous."),
        (2, 5, ""),
    ],
    [
        (0, 4, "Bonne qualité pour le prix, conforme à la photo."),
        (2, 2, "Un petit défaut à la réception. Le reste est correct."),
    ],
    [(1, 5, "Très beau produit, offert à mes parents en souvenir de l'INP-HB.")],
]


class Command(BaseCommand):
    help = "Ajoute des clients et des avis de démonstration (développement uniquement)."

    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError("Réservé au développement (DEBUG=True).")
        User = get_user_model()
        users = []
        for email, first, last, affiliation, civility, phone, address in CUSTOMERS:
            user, created = User.objects.get_or_create(
                email=email, defaults={"first_name": first, "last_name": last, "is_staff": False}
            )
            if created:
                user.set_password(DEMO_PASSWORD)
                user.save(update_fields=["password"])
            if not user.phone:
                user.phone = phone
                user.save(update_fields=["phone"])
            profile, _ = CustomerProfile.objects.get_or_create(
                user=user, defaults={"affiliation": affiliation}
            )
            if not profile.civility:
                profile.civility = civility
                profile.save(update_fields=["civility"])
            if not user.addresses.exists():
                CustomerAddress.objects.create(user=user, is_default=True, **address)
            users.append(user)
            self.stdout.write(f"  client {email}")

        products = list(
            selectors.visible_products().filter(is_coming_soon=False).order_by("id")[: len(REVIEWS)]
        )
        for product, reviews in zip(products, REVIEWS, strict=False):
            for index, rating, comment in reviews:
                _, created = ProductReview.objects.get_or_create(
                    product=product,
                    customer=users[index],
                    defaults={"rating": rating, "comment": comment, "status": ReviewStatus.PUBLISHED},
                )
                if created:
                    self.stdout.write(f"  avis {rating}/5 sur « {product.name} »")
        self.stdout.write(f"  Mot de passe des comptes de démonstration : {DEMO_PASSWORD}")
        self.stdout.write(self.style.SUCCESS("Avis de démonstration prêts."))
