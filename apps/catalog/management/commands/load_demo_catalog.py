"""Charge le catalogue de démonstration : catégories, produits, variantes, stocks, photos, boxes et QR.

Données fictives (prix, stocks) reprises de la démonstration du site Angular, pour travailler et
présenter la boutique sur un vrai backend. Relançable sans risque : un élément déjà présent
(même slug de catégorie, même référence produit, même code de box, QR actif pour le même couple
box–produit) est laissé tel quel.

Tout passe par les services métier : stocks historisés (« Stock initial »), photos ré-encodées avec
miniature, QR générés par le serveur, journal d'audit (auteur : système).

    python manage.py load_demo_catalog              # charge
    python manage.py load_demo_catalog --dry-run    # affiche ce qui serait créé
"""

import json
from pathlib import Path

from django.conf import settings
from django.core.files import File
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.boxes import services as box_services
from apps.boxes.models import Box, QRCode
from apps.catalog import services
from apps.catalog.models import Category, Product

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "demo"


class DryRun(Exception):
    """Annule la transaction en fin de simulation."""


class Command(BaseCommand):
    help = "Charge le catalogue de démonstration (produits, stocks, photos, boxes, QR). Relançable."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Simule sans rien enregistrer.")
        parser.add_argument(
            "--allow-production",
            action="store_true",
            help="Autorise le chargement hors DEBUG (données FICTIVES : jamais sur la boutique réelle).",
        )

    def handle(self, *args, dry_run=False, allow_production=False, **options):
        if not settings.DEBUG and not allow_production:
            raise CommandError(
                "Données fictives : refusé hors DEBUG. Ajoutez --allow-production pour une recette."
            )
        data = json.loads((FIXTURES / "catalog.json").read_text(encoding="utf-8"))
        self.created = {"catégories": 0, "produits": 0, "variantes": 0, "photos": 0, "boxes": 0, "QR": 0}
        try:
            with transaction.atomic():
                categories = self._categories(data["categories"])
                products = self._products(data["products"], categories)
                self._boxes(data["boxes"], products)
                if dry_run:
                    raise DryRun
        except DryRun:
            self.stdout.write(self.style.WARNING("Simulation : rien n'a été enregistré."))
        summary = ", ".join(f"{count} {name}" for name, count in self.created.items())
        self.stdout.write(self.style.SUCCESS(f"Créés : {summary}."))

    # --- Étapes -----------------------------------------------------------------------------

    def _categories(self, rows) -> dict[str, Category]:
        result = {}
        for row in rows:
            category = Category.objects.filter(slug=row["slug"]).first()
            if category is None:
                category = services.create_category(data={**row, "is_active": True}, user=None)
                self.created["catégories"] += 1
            result[row["slug"]] = category
        return result

    def _products(self, rows, categories) -> dict[str, Product]:
        result = {}
        for row in rows:
            product = Product.objects.filter(reference=row["reference"]).first()
            if product is None:
                product = self._create_product(row, categories[row["category"]])
            result[row["slug"]] = product
        return result

    def _create_product(self, row, category) -> Product:
        fields = {
            key: row[key]
            for key in ("slug", "reference", "name", "price_xof", "short_description", "description")
        }
        fields.update(
            category=category,
            compare_at_price_xof=row.get("compare_at_price_xof"),
            is_active=True,
            is_featured=row.get("is_featured", False),
            is_coming_soon=row.get("is_coming_soon", False),
        )
        variants = [
            {"size": size, "color": color, "initial_stock": stock, "position": index}
            for index, (size, color, stock) in enumerate(row["variants"])
        ]
        product = services.create_product(data=fields, variants=variants, user=None)
        self.created["produits"] += 1
        self.created["variantes"] += len(variants)
        for index, (filename, alt_text) in enumerate(row.get("images", [])):
            path = FIXTURES / "images" / filename
            if not path.exists():
                self.stderr.write(f"Photo absente, ignorée : {filename}")
                continue
            with path.open("rb") as handle:
                services.add_product_image(
                    product=product, image=File(handle, name=filename), alt_text=alt_text, is_main=index == 0
                )
            self.created["photos"] += 1
        return product

    def _boxes(self, rows, products) -> None:
        for row in rows:
            box = Box.objects.filter(code=row["code"]).first()
            if box is None:
                data = {
                    key: row.get(key, "") for key in ("code", "label", "site", "location_details", "notes")
                }
                # Créée active : un QR ne se crée que sur une box active ; désactivée ensuite si besoin.
                box = box_services.create_box(data={**data, "is_active": True}, user=None)
                self.created["boxes"] += 1
            for slug in row["products"]:
                product = products[slug]
                if QRCode.objects.filter(box=box, product=product).exists() or not box.is_active:
                    continue
                qr = box_services.create_qr(box=box, product=product, user=None, note="Démonstration")
                self.created["QR"] += 1
                if not row["is_active"]:
                    box_services.deactivate_qr(qr=qr, user=None)
            if not row["is_active"] and box.is_active:
                box_services.set_box_active(box=box, active=False, user=None)
