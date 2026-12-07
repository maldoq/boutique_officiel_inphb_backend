from django import forms
from django.db.models import F, Q
from django_filters import rest_framework as filters

from apps.core.filters import strict_boolean
from apps.core.text import search_terms

from .choices import Availability
from .models import Category, Product
from .selectors import visible_categories

ORDERINGS = {
    "price": ("price_from", "id"),
    "-price": ("-price_from", "-id"),
    "name": ("name", "id"),
    "-name": ("-name", "-id"),
    "created_at": ("created_at", "id"),
    "-created_at": ("-created_at", "-id"),
    # Mieux notés d'abord ; les produits sans avis à la fin.
    "-rating": (F("rating_average").desc(nulls_last=True), "-rating_count", "-id"),
}
ADMIN_ORDERINGS = {**ORDERINGS, "updated_at": ("updated_at", "id"), "-updated_at": ("-updated_at", "-id")}


class ProductFilterForm(forms.Form):
    def clean(self):
        cleaned = super().clean()
        low, high = cleaned.get("min_price"), cleaned.get("max_price")
        if low is not None and high is not None and low > high:
            raise forms.ValidationError(
                {"max_price": "Le prix maximum doit être supérieur ou égal au minimum."}
            )
        return cleaned


class ProductFilter(filters.FilterSet):
    """Filtres du catalogue public. Prix : prix « à partir de » réellement payé."""

    orderings = ORDERINGS

    search = filters.CharFilter(method="filter_search", max_length=100, label="Recherche (sans accents)")
    category = filters.CharFilter(
        method="filter_category", label="Slug de catégorie (sous-catégories incluses)"
    )
    min_price = filters.NumberFilter(field_name="price_from", lookup_expr="gte", min_value=0)
    max_price = filters.NumberFilter(field_name="price_from", lookup_expr="lte", min_value=0)
    availability = filters.ChoiceFilter(field_name="availability_code", choices=Availability.choices)
    featured = strict_boolean("is_featured")
    min_rating = filters.NumberFilter(
        field_name="rating_average",
        lookup_expr="gte",
        min_value=1,
        max_value=5,
        label="Note moyenne minimale (avis publiés), ex. 4",
    )
    ordering = filters.ChoiceFilter(
        method="filter_ordering",
        choices=[(key, key) for key in ORDERINGS],
        label="Tri : price, -price, name, -name, created_at, -created_at, -rating",
    )

    class Meta:
        model = Product
        fields = []
        form = ProductFilterForm

    def filter_search(self, queryset, name, value):
        for term in search_terms(value):
            queryset = queryset.filter(search_text__contains=term)
        return queryset

    def filter_category(self, queryset, name, value):
        category = visible_categories().filter(slug=value).first()
        if category is None:
            return queryset.none()
        return queryset.filter(Q(category=category) | Q(category__parent=category))

    def filter_ordering(self, queryset, name, value):
        return queryset.order_by(*self.orderings[value])


class AdminProductFilter(ProductFilter):
    """Filtres de l'admin : produits inactifs compris, catégorie par identifiant, alerte de stock."""

    orderings = ADMIN_ORDERINGS

    category = filters.NumberFilter(method="filter_category_id", label="Identifiant de catégorie")
    is_active = strict_boolean("is_active")
    low_stock = strict_boolean("has_low_stock", label="Au moins une variante active sous son seuil")
    ordering = filters.ChoiceFilter(method="filter_ordering", choices=[(key, key) for key in ADMIN_ORDERINGS])

    def filter_category_id(self, queryset, name, value):
        return queryset.filter(Q(category_id=value) | Q(category__parent_id=value))


class AdminCategoryFilter(filters.FilterSet):
    is_active = strict_boolean("is_active")
    parent = filters.NumberFilter(field_name="parent_id")
    root = strict_boolean("parent", method="filter_root", label="true : catégories racines uniquement")

    class Meta:
        model = Category
        fields = []

    def filter_root(self, queryset, name, value):
        return queryset.filter(parent__isnull=value)
