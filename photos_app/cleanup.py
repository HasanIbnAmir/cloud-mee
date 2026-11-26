from __future__ import annotations

import logging
import os
import sys
import threading
from typing import BinaryIO

from django.conf import settings
from django.db import close_old_connections
from django.utils import timezone

logger = logging.getLogger(__name__)

_cleanup_thread_started = False
_cleanup_thread_lock = threading.Lock()

# Management commands that should NOT launch the background sweeper thread.
_SKIP_COMMANDS = {
    'makemigrations',
    'migrate',
    'test',
    'check',
    'shell',
    'dbshell',
    'collectstatic',
    'createsuperuser',
    'ensure_admin',
    'changepassword',
    'cleanup_expired_files',
    'showmigrations',
    'sqlmigrate',
    'flush',
    'dumpdata',
    'loaddata',
}


def purge_expired_files() -> int:
    """Delete all expired SharedBundle rows (cascading to SharedFile & files on disk)."""
    from .models import SharedBundle

    now = timezone.now()
    expired_qs = SharedBundle.objects.filter(expires_at__lte=now)
    deleted_count = 0
    for bundle in expired_qs.iterator():
        try:
            bundle.delete()
            deleted_count += 1
        except Exception:
            logger.exception('Failed to purge expired bundle %s', bundle.token)
    return deleted_count


def _should_start_background_cleanup() -> bool:
    if not getattr(settings, 'CLOUDMEE_ENABLE_BACKGROUND_CLEANUP', True):
        return False

    argv = [arg.lower() for arg in sys.argv]
    if any(cmd in argv for cmd in _SKIP_COMMANDS):
        return False

    # Under Django's dev runserver with autoreload, only start in the child process.
    if 'runserver' in argv and '--noreload' not in argv:
        if os.environ.get('RUN_MAIN') != 'true':
            return False

    return True


def _cleanup_loop(interval_seconds: int) -> None:
    stop_event = threading.Event()
    while not stop_event.wait(interval_seconds):
        try:
            close_old_connections()
            purged = purge_expired_files()
            if purged:
                logger.info('Cloud Mee cleanup removed %d expired transfer(s).', purged)
        except Exception:
            logger.exception('Error during periodic expired-file cleanup.')
        finally:
            close_old_connections()


def start_cleanup_thread() -> None:
    """Start the background daemon thread that purges expired uploads periodically."""
    global _cleanup_thread_started
    if not _should_start_background_cleanup():
        return

    with _cleanup_thread_lock:
        if _cleanup_thread_started:
            return
        interval = max(5, int(getattr(settings, 'CLOUDMEE_CLEANUP_INTERVAL_SECONDS', 30)))
        thread = threading.Thread(
            target=_cleanup_loop,
            args=(interval,),
            name='cloudmee-expiry-cleaner',
            daemon=True,
        )
        thread.start()
        _cleanup_thread_started = True


class CleanupOnCloseFileWrapper:
    """
    File wrapper for FileResponse that closes the underlying file handle first,
    then optionally deletes temporary file path(s) and/or a SharedBundle DB record.
    Safe on Windows (unlinks only after the handle is closed).
    """

    def __init__(
        self,
        file_obj: BinaryIO,
        *,
        unlink_paths: list[str] | None = None,
        delete_bundle_pk: int | None = None,
    ):
        self._file = file_obj
        self._unlink_paths = list(unlink_paths or [])
        self._delete_bundle_pk = delete_bundle_pk
        self._cleaned_up = False

    def read(self, size: int = -1) -> bytes:
        return self._file.read(size)

    def __iter__(self):
        return iter(self._file)

    def close(self) -> None:
        if self._cleaned_up:
            return
        self._cleaned_up = True
        try:
            self._file.close()
        finally:
            for path in self._unlink_paths:
                try:
                    if path and os.path.exists(path):
                        os.remove(path)
                except OSError:
                    logger.warning('Could not remove temporary/burned file %s', path)
            if self._delete_bundle_pk is not None:
                try:
                    from .models import SharedBundle

                    SharedBundle.objects.filter(pk=self._delete_bundle_pk).delete()
                except Exception:
                    logger.exception(
                        'Could not delete DB record for burned bundle pk=%s',
                        self._delete_bundle_pk,
                    )

    def __getattr__(self, name: str):
        return getattr(self._file, name)
