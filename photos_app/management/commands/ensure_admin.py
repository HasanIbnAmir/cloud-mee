from __future__ import annotations

import os

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = 'Create or update the Django admin superuser from environment variables.'

    def handle(self, *args, **options):
        username = os.environ.get('DJANGO_ADMIN_USERNAME', '').strip()
        password = os.environ.get('DJANGO_ADMIN_PASSWORD', '').strip()
        email = os.environ.get('DJANGO_ADMIN_EMAIL', '').strip()

        if not username or not password:
            self.stdout.write('ensure_admin: DJANGO_ADMIN_USERNAME or DJANGO_ADMIN_PASSWORD not set; skipping.')
            return

        User = get_user_model()
        user, created = User.objects.get_or_create(
            username=username,
            defaults={'email': email, 'is_staff': True, 'is_superuser': True},
        )
        user.is_staff = True
        user.is_superuser = True
        if email:
            user.email = email
        user.set_password(password)
        user.save()

        action = 'Created' if created else 'Updated'
        self.stdout.write(self.style.SUCCESS(f'ensure_admin: {action} admin user "{username}".'))
