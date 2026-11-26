from django.core.management.base import BaseCommand

from photos_app.cleanup import purge_expired_files


class Command(BaseCommand):
    help = 'Delete all expired temporary files from disk and the database.'

    def handle(self, *args, **options):
        removed = purge_expired_files()
        self.stdout.write(self.style.SUCCESS(f'Removed {removed} expired file(s).'))
