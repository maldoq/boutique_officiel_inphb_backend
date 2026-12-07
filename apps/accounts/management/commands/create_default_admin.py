
import os

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Creates the default administrator if it does not exist."

    def handle(self, *args, **options):
        User = get_user_model()

        username_field = User.USERNAME_FIELD
        username = os.environ.get("DJANGO_SUPERUSER_USERNAME")
        password = os.environ.get("DJANGO_SUPERUSER_PASSWORD")
        email = os.environ.get("DJANGO_SUPERUSER_EMAIL", "")

        if not username or not password:
            raise CommandError(
                "DJANGO_SUPERUSER_USERNAME and "
                "DJANGO_SUPERUSER_PASSWORD are required."
            )

        user = User.objects.filter(
            **{username_field: username}
        ).first()

        if user:
            self.stdout.write(
                self.style.WARNING(
                    "Default administrator already exists."
                )
            )
            return

        user = User(**{username_field: username})

        if any(field.name == "email" for field in User._meta.fields):
            user.email = email

        user.is_staff = True
        user.is_superuser = True
        user.set_password(password)
        user.save()

        self.stdout.write(
            self.style.SUCCESS("Default administrator created.")
        )
