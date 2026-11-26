from django.apps import AppConfig


class PhotosAppConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'photos_app'
    verbose_name = 'Cloud Mee Files'

    def ready(self) -> None:
        from .cleanup import start_cleanup_thread

        start_cleanup_thread()
