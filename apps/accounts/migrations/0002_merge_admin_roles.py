"""Responsable boutique, Marketing et Statistiques et audit sont réunis dans Administrateur général."""

from django.db import migrations

MERGED = ("RESPONSABLE_BOUTIQUE", "MARKETING", "STATS_AUDIT")


def merge_roles(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    User = apps.get_model("accounts", "User")
    old = Group.objects.filter(name__in=MERGED)
    members = User.objects.filter(groups__in=old).distinct()
    if members.exists():
        admin, _ = Group.objects.get_or_create(name="ADMIN_GENERAL")
        for user in members:
            user.groups.add(admin)
    old.delete()


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0001_initial"),
        ("auth", "0012_alter_user_first_name_max_length"),
    ]

    # Sans retour automatique : on ne sait plus qui portait lequel des anciens rôles.
    operations = [migrations.RunPython(merge_roles, migrations.RunPython.noop)]
