from __future__ import annotations

import os
import re
import secrets
import uuid
from datetime import timedelta

from django.conf import settings
from django.db import models
from django.db.models.signals import post_delete
from django.dispatch import receiver
from django.utils import timezone


SAFE_IMAGE_MIME_TYPES = frozenset({
    'image/png',
    'image/jpeg',
    'image/gif',
    'image/webp',
})

SAFE_EXT_RE = re.compile(r'^\.[a-zA-Z0-9]{1,12}$')


def generate_share_token() -> str:
    """Generate a short, unguessable URL-safe share token (96 bits of entropy)."""
    return secrets.token_urlsafe(12)


def generate_pickup_code() -> str:
    """Generate a 6-digit numeric pickup code (e.g. '482917')."""
    return f'{secrets.randbelow(1_000_000):06d}'


def sanitize_filename(name: str) -> str:
    """Strip paths and unsafe control characters from an uploaded filename."""
    base = os.path.basename(name or '').replace('\x00', '').strip()
    base = re.sub(r'[\r\n\t]+', ' ', base)
    if not base or base in {'.', '..'}:
        return 'file'
    if len(base) > 255:
        stem, ext = os.path.splitext(base)
        base = f'{stem[:255 - len(ext)]}{ext}'
    return base


def upload_to_uuid_path(instance: 'SharedFile', filename: str) -> str:
    """Store uploads under an opaque UUID filename to avoid collisions and traversal."""
    _, ext = os.path.splitext(filename or '')
    safe_ext = ext.lower() if SAFE_EXT_RE.match(ext) else ''
    return f'uploads/{uuid.uuid4().hex}{safe_ext}'


def default_expiry():
    allowed = getattr(settings, 'CLOUDMEE_ALLOWED_EXPIRY_MINUTES', (3, 5))
    minutes = getattr(settings, 'CLOUDMEE_DEFAULT_EXPIRY_MINUTES', 5)
    if minutes not in allowed:
        minutes = allowed[-1]
    return timezone.now() + timedelta(minutes=minutes)


def format_file_size(num_bytes: int) -> str:
    size = float(max(0, num_bytes))
    for unit in ('B', 'KB', 'MB', 'GB'):
        if size < 1024 or unit == 'GB':
            return f'{int(size)} {unit}' if unit == 'B' else f'{size:.1f} {unit}'
        size /= 1024
    return f'{num_bytes} B'


class SharedBundle(models.Model):
    """A shareable transfer containing either 1+ files or a temporary text snippet."""

    KIND_FILES = 'files'
    KIND_TEXT = 'text'
    KIND_CHOICES = [
        (KIND_FILES, 'Files'),
        (KIND_TEXT, 'Text Snippet'),
    ]

    token = models.CharField(
        max_length=32,
        unique=True,
        db_index=True,
        default=generate_share_token,
        editable=False,
    )
    pickup_code = models.CharField(
        max_length=6,
        unique=True,
        db_index=True,
        default=generate_pickup_code,
        editable=False,
    )
    kind = models.CharField(
        max_length=10,
        choices=KIND_CHOICES,
        default=KIND_FILES,
    )
    text_title = models.CharField(max_length=120, blank=True, default='')
    text_content = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(db_index=True, default=default_expiry)
    burn_after_download = models.BooleanField(default=False)
    download_count = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['-created_at']

    def __str__(self) -> str:
        return f'Bundle {self.token} [{self.formatted_pickup_code}] ({self.kind})'

    @classmethod
    def allocate_unique_pickup_code(cls) -> str:
        """Pick a 6-digit code not currently in use."""
        for _ in range(30):
            candidate = generate_pickup_code()
            if not cls.objects.filter(pickup_code=candidate).exists():
                return candidate
        raise RuntimeError('Unable to allocate a unique 6-digit pickup code.')

    @property
    def formatted_pickup_code(self) -> str:
        code = self.pickup_code or ''
        if len(code) == 6:
            return f'{code[:3]} {code[3:]}'
        return code

    @property
    def is_text(self) -> bool:
        return self.kind == self.KIND_TEXT

    @property
    def is_expired(self) -> bool:
        if timezone.now() >= self.expires_at:
            return True
        if self.burn_after_download and self.download_count >= 1:
            return True
        return False

    @property
    def remaining_seconds(self) -> int:
        if self.is_expired:
            return 0
        delta = self.expires_at - timezone.now()
        return max(0, int(delta.total_seconds()))

    @property
    def total_lifetime_seconds(self) -> int:
        if not self.created_at:
            return getattr(settings, 'CLOUDMEE_DEFAULT_EXPIRY_MINUTES', 10) * 60
        return max(1, int((self.expires_at - self.created_at).total_seconds()))

    @property
    def file_count(self) -> int:
        return self.files.count()

    @property
    def is_batch(self) -> bool:
        return not self.is_text and self.file_count > 1

    @property
    def total_size_bytes(self) -> int:
        if self.is_text:
            return len(self.text_content.encode('utf-8'))
        return sum(self.files.values_list('size_bytes', flat=True))

    @property
    def formatted_total_size(self) -> str:
        return format_file_size(self.total_size_bytes)

    @property
    def text_line_count(self) -> int:
        if not self.text_content:
            return 0
        return self.text_content.count('\n') + 1

    @property
    def display_title(self) -> str:
        if self.is_text:
            return self.text_title.strip() or 'Shared Text Snippet'
        items = list(self.files.all())
        if len(items) == 1:
            return items[0].original_name
        if not items:
            return 'Empty transfer'
        image_count = sum(1 for item in items if item.is_image)
        if image_count == len(items):
            return f'{len(items)} images'
        return f'{len(items)} files'


class SharedFile(models.Model):
    bundle = models.ForeignKey(
        SharedBundle,
        related_name='files',
        on_delete=models.CASCADE,
    )
    token = models.CharField(
        max_length=32,
        unique=True,
        db_index=True,
        default=generate_share_token,
        editable=False,
    )
    file = models.FileField(upload_to=upload_to_uuid_path)
    original_name = models.CharField(max_length=255)
    content_type = models.CharField(max_length=127, blank=True, default='application/octet-stream')
    size_bytes = models.BigIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['id']

    def __str__(self) -> str:
        return f'{self.original_name} ({self.token})'

    @property
    def is_image(self) -> bool:
        return self.content_type.lower() in SAFE_IMAGE_MIME_TYPES

    @property
    def formatted_size(self) -> str:
        return format_file_size(self.size_bytes)

    def delete_stored_file(self) -> None:
        """Best-effort removal of the underlying file from storage."""
        if not self.file:
            return
        storage = self.file.storage
        file_name = self.file.name
        if not file_name:
            return
        try:
            if storage.exists(file_name):
                storage.delete(file_name)
        except OSError:
            pass


@receiver(post_delete, sender=SharedFile)
def _cleanup_file_on_delete(sender, instance: SharedFile, **kwargs) -> None:
    if getattr(instance, '_skip_file_delete', False):
        return
    instance.delete_stored_file()
