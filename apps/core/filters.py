from django import forms
from django_filters import rest_framework as filters


class DateRangeForm(forms.Form):
    """Filtres date_from / date_to : 400 si la fin précède le début."""

    def clean(self):
        cleaned = super().clean()
        start, end = cleaned.get("date_from"), cleaned.get("date_to")
        if start and end and start > end:
            raise forms.ValidationError(
                {"date_to": "La date de fin doit être postérieure ou égale au début."}
            )
        return cleaned


def strict_boolean(field_name: str, **kwargs):
    """Filtre oui/non strict : toute valeur autre que true/false renvoie 400 (au lieu d'être ignorée)."""
    return filters.TypedChoiceFilter(
        field_name=field_name,
        choices=[("true", "true"), ("false", "false")],
        coerce=lambda value: value == "true",
        **kwargs,
    )
