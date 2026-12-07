from django.db.models import Q
from django_filters import rest_framework as filters

from apps.core.choices import Channel
from apps.tracking.filters import EventFilterForm

from .choices import FulfillmentMethod, OrderStatus, PaymentMethod, PaymentStatus
from .models import Order


class AdminOrderFilter(filters.FilterSet):
    """Filtres de la liste admin. Dates incluses, au fuseau de la boutique (Africa/Abidjan)."""

    status = filters.ChoiceFilter(choices=OrderStatus.choices)
    payment_status = filters.ChoiceFilter(choices=PaymentStatus.choices)
    payment_method = filters.ChoiceFilter(choices=PaymentMethod.choices)
    fulfillment_method = filters.ChoiceFilter(choices=FulfillmentMethod.choices)
    channel = filters.ChoiceFilter(choices=Channel.choices)
    pickup_point = filters.NumberFilter(field_name="pickup_point_id")
    box = filters.NumberFilter(method="filter_box", label="Box source (au moins une ligne attribuée)")
    search = filters.CharFilter(method="filter_search", label="Référence, nom, téléphone ou code de retrait")
    date_from = filters.DateFilter(field_name="created_at", lookup_expr="date__gte", label="AAAA-MM-JJ")
    date_to = filters.DateFilter(field_name="created_at", lookup_expr="date__lte", label="AAAA-MM-JJ")

    class Meta:
        model = Order
        fields = []
        form = EventFilterForm  # même contrôle « date de fin ≥ début »

    def filter_box(self, queryset, name, value):
        return queryset.filter(items__source_box_id=value).distinct()

    def filter_search(self, queryset, name, value):
        value = (value or "").strip()
        if not value:
            return queryset
        compact = "".join(value.split())
        condition = (
            Q(public_reference__icontains=compact)
            | Q(pickup_code__iexact=compact)
            | Q(customer_last_name__icontains=value)
            | Q(customer_first_name__icontains=value)
            | Q(customer_email__icontains=value)
        )
        digits = "".join(ch for ch in value if ch.isdigit())
        if len(digits) >= 4:
            condition |= Q(customer_phone__contains=digits[-10:])
        words = value.split()
        if len(words) >= 2:  # « Awa Koné » ou « Koné Awa »
            first, rest = words[0], " ".join(words[1:])
            condition |= Q(customer_first_name__icontains=first, customer_last_name__icontains=rest)
            condition |= Q(customer_last_name__icontains=first, customer_first_name__icontains=rest)
        return queryset.filter(condition)
