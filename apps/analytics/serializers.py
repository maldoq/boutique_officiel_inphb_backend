from rest_framework import serializers

from .selectors import MAX_PERIOD_DAYS, Period


class PeriodParamsSerializer(serializers.Serializer):
    """Période en dates incluses (AAAA-MM-JJ). Par défaut : les 30 derniers jours."""

    date_from = serializers.DateField(required=False, allow_null=True)
    date_to = serializers.DateField(required=False, allow_null=True)

    def validate(self, attrs):
        default = Period.default()
        start = attrs.get("date_from") or None
        end = attrs.get("date_to") or None
        if start and not end:
            end = max(start, default.date_to)
        if end and not start:
            start = end - (default.date_to - default.date_from)
        start, end = start or default.date_from, end or default.date_to
        if start > end:
            raise serializers.ValidationError(
                {"date_to": ["La date de fin doit être postérieure ou égale au début."]}
            )
        if (end - start).days + 1 > MAX_PERIOD_DAYS:
            raise serializers.ValidationError({"date_from": [f"Période limitée à {MAX_PERIOD_DAYS} jours."]})
        attrs["period"] = Period(start, end)
        return attrs


class BoxPerformanceParamsSerializer(PeriodParamsSerializer):
    group_by = serializers.ChoiceField(choices=["box", "box_product"], default="box")
    box = serializers.IntegerField(required=False, allow_null=True, min_value=1)
