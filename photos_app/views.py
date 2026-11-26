from __future__ import annotations

import io
import json
import mimetypes
import os
import re
import tempfile
import zipfile
from datetime import timedelta

import segno
from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.db.models import F
from django.http import FileResponse, HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .cleanup import CleanupOnCloseFileWrapper, purge_expired_files
from .models import SharedBundle, SharedFile, sanitize_filename

OWNED_TOKENS_SESSION_KEY = 'cloudmee_owned_tokens'
MAX_OWNED_TOKENS = 50
PICKUP_CODE_RE = re.compile(r'^\d{6}$')

ALREADY_COMPRESSED_EXTS = frozenset({
    '.jpg', '.jpeg', '.png', '.gif', '.webp', '.avif', '.heic',
    '.mp4', '.mov', '.mkv', '.webm', '.mp3', '.aac', '.ogg', '.flac',
    '.zip', '.gz', '.bz2', '.xz', '.7z', '.rar', '.pdf', '.docx', '.xlsx', '.pptx',
})


def _get_default_expiry_minutes() -> int:
    allowed = getattr(settings, 'CLOUDMEE_ALLOWED_EXPIRY_MINUTES', (3, 5))
    configured = getattr(settings, 'CLOUDMEE_DEFAULT_EXPIRY_MINUTES', 5)
    return configured if configured in allowed else allowed[-1]


def _get_allowed_expiry_options() -> list[dict]:
    allowed = getattr(settings, 'CLOUDMEE_ALLOWED_EXPIRY_MINUTES', (3, 5))
    default_minutes = _get_default_expiry_minutes()
    options = []
    for mins in allowed:
        label = '1 hour' if mins == 60 else f'{mins} min'
        options.append({
            'minutes': mins,
            'label': label,
            'is_default': mins == default_minutes,
        })
    return options


def _parse_expiry_minutes(raw_value: str | None) -> int:
    allowed = getattr(settings, 'CLOUDMEE_ALLOWED_EXPIRY_MINUTES', (3, 5))
    default_minutes = _get_default_expiry_minutes()
    if not raw_value:
        return default_minutes
    try:
        parsed = int(raw_value)
    except (TypeError, ValueError):
        return default_minutes
    return parsed if parsed in allowed else default_minutes


def _parse_bool(raw_value: str | bool | None) -> bool:
    if isinstance(raw_value, bool):
        return raw_value
    if not raw_value:
        return False
    return str(raw_value).strip().lower() in {'1', 'true', 'yes', 'on'}


def _client_ip(request: HttpRequest) -> str:
    forwarded = request.META.get('HTTP_X_FORWARDED_FOR', '')
    if forwarded:
        return forwarded.split(',')[0].strip() or 'unknown'
    return request.META.get('REMOTE_ADDR', 'unknown')


def _pickup_rate_key(request: HttpRequest) -> str:
    return f'cloudmee:pickup_fail:{_client_ip(request)}'


def _is_pickup_rate_limited(request: HttpRequest) -> bool:
    limit = int(getattr(settings, 'CLOUDMEE_PICKUP_RATE_LIMIT', 15))
    return cache.get(_pickup_rate_key(request), 0) >= limit


def _record_pickup_failure(request: HttpRequest) -> None:
    key = _pickup_rate_key(request)
    current = cache.get(key, 0)
    cache.set(key, current + 1, timeout=60)


def _remember_owned_token(request: HttpRequest, token: str) -> None:
    owned = list(request.session.get(OWNED_TOKENS_SESSION_KEY, []))
    if token not in owned:
        owned.append(token)
    request.session[OWNED_TOKENS_SESSION_KEY] = owned[-MAX_OWNED_TOKENS:]
    request.session.modified = True


def _is_owned_token(request: HttpRequest, token: str) -> bool:
    return token in request.session.get(OWNED_TOKENS_SESSION_KEY, [])


def _can_delete_token(request: HttpRequest, token: str) -> bool:
    if _is_owned_token(request, token):
        return True
    user = getattr(request, 'user', None)
    return bool(user and user.is_authenticated and user.is_staff)


def _is_bundle_valid(bundle: SharedBundle) -> bool:
    if bundle.is_expired:
        return False
    if bundle.is_text:
        return bool(bundle.text_content)
    return bundle.files.count() > 0


def _get_active_bundle_or_none(token: str) -> SharedBundle | None:
    bundle = SharedBundle.objects.prefetch_related('files').filter(token=token).first()
    if not bundle:
        return None
    if not _is_bundle_valid(bundle):
        bundle.delete()
        return None
    return bundle


def _get_active_bundle_by_pickup_code(code: str) -> SharedBundle | None:
    bundle = SharedBundle.objects.prefetch_related('files').filter(pickup_code=code).first()
    if not bundle:
        return None
    if not _is_bundle_valid(bundle):
        bundle.delete()
        return None
    return bundle


def _render_expired(request: HttpRequest, reason: str = 'expired') -> HttpResponse:
    response = render(request, 'expired.html', {'reason': reason}, status=410)
    response['Cache-Control'] = 'no-store'
    return response


def _collect_uploaded_files(request: HttpRequest) -> list:
    files = request.FILES.getlist('files')
    if not files:
        files = request.FILES.getlist('file')
    if not files:
        files = request.FILES.getlist('img')
    return files


def _handle_batch_upload(request: HttpRequest) -> tuple[SharedBundle | None, str | None, int]:
    """Validate and persist 1 or more uploaded files into one SharedBundle."""
    uploaded_files = _collect_uploaded_files(request)
    if not uploaded_files:
        return None, 'Please choose at least one file to upload.', 400

    max_files = getattr(settings, 'CLOUDMEE_MAX_FILES_PER_UPLOAD', 25)
    if len(uploaded_files) > max_files:
        return None, f'Too many files. You can upload up to {max_files} files at once.', 400

    max_bytes = getattr(settings, 'CLOUDMEE_MAX_UPLOAD_BYTES', 100 * 1024 * 1024)
    max_mb = getattr(settings, 'CLOUDMEE_MAX_UPLOAD_MB', 100)

    total_size = 0
    for uploaded in uploaded_files:
        if uploaded.size <= 0:
            clean = sanitize_filename(uploaded.name)
            return None, f'Empty files cannot be uploaded ({clean}).', 400
        total_size += uploaded.size

    if total_size > max_bytes:
        return None, f'Total upload size exceeds the {max_mb} MB limit.', 413

    expiry_minutes = _parse_expiry_minutes(request.POST.get('expiry_minutes'))
    burn_after_download = _parse_bool(request.POST.get('burn_after_download'))
    expires_at = timezone.now() + timedelta(minutes=expiry_minutes)

    created_files: list[SharedFile] = []
    try:
        with transaction.atomic():
            bundle = SharedBundle.objects.create(
                kind=SharedBundle.KIND_FILES,
                pickup_code=SharedBundle.allocate_unique_pickup_code(),
                expires_at=expires_at,
                burn_after_download=burn_after_download,
            )
            for uploaded in uploaded_files:
                clean_name = sanitize_filename(uploaded.name)
                guessed_type, _ = mimetypes.guess_type(clean_name)
                content_type = (
                    getattr(uploaded, 'content_type', None)
                    or guessed_type
                    or 'application/octet-stream'
                )[:127]
                item = SharedFile.objects.create(
                    bundle=bundle,
                    file=uploaded,
                    original_name=clean_name,
                    content_type=content_type,
                    size_bytes=uploaded.size,
                )
                created_files.append(item)
    except Exception:
        for item in created_files:
            item.delete_stored_file()
        raise

    _remember_owned_token(request, bundle.token)
    return bundle, None, 201


def _handle_text_upload(request: HttpRequest) -> tuple[SharedBundle | None, str | None, int]:
    """Validate and persist a temporary text/code snippet into one SharedBundle."""
    if request.content_type and 'application/json' in request.content_type:
        try:
            payload = json.loads(request.body.decode('utf-8') or '{}')
        except (ValueError, UnicodeDecodeError):
            return None, 'Invalid JSON payload.', 400
    else:
        payload = request.POST

    raw_text = payload.get('text_content', '')
    if not isinstance(raw_text, str) or not raw_text.strip():
        return None, 'Please enter some text or code to share.', 400

    max_chars = int(getattr(settings, 'CLOUDMEE_MAX_TEXT_CHARS', 200_000))
    if len(raw_text) > max_chars:
        return None, f'Text is too long. Maximum length is {max_chars:,} characters.', 413

    raw_title = payload.get('text_title', '')
    clean_title = (raw_title if isinstance(raw_title, str) else '').strip()[:120]

    expiry_minutes = _parse_expiry_minutes(str(payload.get('expiry_minutes') or ''))
    burn_after_download = _parse_bool(payload.get('burn_after_download'))
    expires_at = timezone.now() + timedelta(minutes=expiry_minutes)

    bundle = SharedBundle.objects.create(
        kind=SharedBundle.KIND_TEXT,
        pickup_code=SharedBundle.allocate_unique_pickup_code(),
        text_title=clean_title,
        text_content=raw_text,
        expires_at=expires_at,
        burn_after_download=burn_after_download,
    )
    _remember_owned_token(request, bundle.token)
    return bundle, None, 201


def _serialize_bundle(request: HttpRequest, bundle: SharedBundle) -> dict:
    files = list(bundle.files.all()) if not bundle.is_text else []
    share_path = reverse('photos_app:share_detail', args=[bundle.token])
    download_path = reverse('photos_app:download_file', args=[bundle.token])
    qr_path = reverse('photos_app:qr_code', args=[bundle.token])
    delete_path = reverse('photos_app:delete_file', args=[bundle.token])

    serialized_files = []
    for item in files:
        serialized_files.append({
            'token': item.token,
            'original_name': item.original_name,
            'content_type': item.content_type,
            'size_bytes': item.size_bytes,
            'formatted_size': item.formatted_size,
            'is_image': item.is_image,
            'preview_url': reverse('photos_app:preview_bundle_file', args=[bundle.token, item.token])
            if item.is_image
            else None,
            'download_url': reverse('photos_app:download_single_file', args=[bundle.token, item.token]),
        })

    first_file = files[0] if len(files) == 1 else None
    return {
        'token': bundle.token,
        'pickup_code': bundle.pickup_code,
        'formatted_pickup_code': bundle.formatted_pickup_code,
        'kind': bundle.kind,
        'is_text': bundle.is_text,
        'share_url': request.build_absolute_uri(share_path),
        'download_url': request.build_absolute_uri(download_path),
        'qr_url': qr_path,
        'delete_url': delete_path,
        'display_title': bundle.display_title,
        'original_name': first_file.original_name if first_file else bundle.display_title,
        'file_count': len(files),
        'is_batch': len(files) > 1,
        'size_bytes': bundle.total_size_bytes,
        'formatted_size': bundle.formatted_total_size,
        'line_count': bundle.text_line_count if bundle.is_text else 0,
        'expires_at': bundle.expires_at.isoformat(),
        'remaining_seconds': bundle.remaining_seconds,
        'total_lifetime_seconds': bundle.total_lifetime_seconds,
        'burn_after_download': bundle.burn_after_download,
        'is_image': bool(first_file and first_file.is_image),
        'files': serialized_files,
    }


def _dedupe_zip_name(name: str, seen: set[str]) -> str:
    candidate = name
    stem, ext = os.path.splitext(name)
    counter = 2
    while candidate.lower() in seen:
        candidate = f'{stem} ({counter}){ext}'
        counter += 1
    seen.add(candidate.lower())
    return candidate


def _build_bundle_zip(files: list[SharedFile]) -> str:
    """Create a temporary zip file on disk containing all files in the bundle."""
    tmp = tempfile.NamedTemporaryFile(prefix='cloudmee_batch_', suffix='.zip', delete=False)
    zip_path = tmp.name
    tmp.close()

    seen_names: set[str] = set()
    try:
        with zipfile.ZipFile(zip_path, mode='w', allowZip64=True) as zf:
            for item in files:
                if not item.file or not item.file.storage.exists(item.file.name):
                    continue
                arcname = _dedupe_zip_name(item.original_name, seen_names)
                _, ext = os.path.splitext(arcname)
                compress_type = (
                    zipfile.ZIP_STORED
                    if ext.lower() in ALREADY_COMPRESSED_EXTS
                    else zipfile.ZIP_DEFLATED
                )
                zf.write(item.file.path, arcname=arcname, compress_type=compress_type)
    except Exception:
        if os.path.exists(zip_path):
            os.remove(zip_path)
        raise

    return zip_path


def _stream_single_file(
    shared_file: SharedFile,
    *,
    burn_bundle_pk: int | None = None,
) -> HttpResponse | None:
    if not shared_file.file or not shared_file.file.storage.exists(shared_file.file.name):
        return None

    file_path = shared_file.file.path
    try:
        file_handle = open(file_path, 'rb')
    except OSError:
        return None

    if burn_bundle_pk is not None:
        stream_obj = CleanupOnCloseFileWrapper(
            file_handle,
            unlink_paths=[file_path],
            delete_bundle_pk=burn_bundle_pk,
        )
    else:
        stream_obj = file_handle

    response = FileResponse(
        stream_obj,
        as_attachment=True,
        filename=shared_file.original_name,
        content_type='application/octet-stream',
    )
    response['Cache-Control'] = 'no-store, no-cache, must-revalidate'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


def _build_index_context(**extra) -> dict:
    ctx = {
        'max_upload_mb': getattr(settings, 'CLOUDMEE_MAX_UPLOAD_MB', 100),
        'max_upload_bytes': getattr(settings, 'CLOUDMEE_MAX_UPLOAD_BYTES', 100 * 1024 * 1024),
        'max_files_per_upload': getattr(settings, 'CLOUDMEE_MAX_FILES_PER_UPLOAD', 25),
        'max_text_chars': getattr(settings, 'CLOUDMEE_MAX_TEXT_CHARS', 200_000),
        'default_expiry_minutes': _get_default_expiry_minutes(),
        'expiry_options': _get_allowed_expiry_options(),
    }
    ctx.update(extra)
    return ctx


@require_http_methods(['GET', 'POST'])
def index(request: HttpRequest) -> HttpResponse:
    purge_expired_files()
    context = _build_index_context()

    if request.method == 'POST':
        if request.POST.get('mode') == 'text':
            bundle, error_message, status_code = _handle_text_upload(request)
        else:
            bundle, error_message, status_code = _handle_batch_upload(request)
        if error_message or bundle is None:
            context['error_message'] = error_message
            return render(request, 'index.html', context, status=status_code)
        return redirect('photos_app:share_detail', token=bundle.token)

    return render(request, 'index.html', context)


@require_POST
def upload_file(request: HttpRequest) -> JsonResponse:
    purge_expired_files()
    bundle, error_message, status_code = _handle_batch_upload(request)
    if error_message or bundle is None:
        return JsonResponse({'error': error_message or 'Upload failed.'}, status=status_code)
    return JsonResponse(_serialize_bundle(request, bundle), status=201)


@require_POST
def upload_text(request: HttpRequest) -> JsonResponse:
    purge_expired_files()
    bundle, error_message, status_code = _handle_text_upload(request)
    if error_message or bundle is None:
        return JsonResponse({'error': error_message or 'Could not save text.'}, status=status_code)
    return JsonResponse(_serialize_bundle(request, bundle), status=201)


def _normalize_pickup_code(raw: str | None) -> str:
    return re.sub(r'[\s-]+', '', (raw or '').strip())


@require_POST
def pickup_lookup(request: HttpRequest) -> JsonResponse:
    purge_expired_files()

    if _is_pickup_rate_limited(request):
        return JsonResponse(
            {'error': 'Too many invalid attempts. Please wait a minute and try again.'},
            status=429,
        )

    if request.content_type and 'application/json' in request.content_type:
        try:
            payload = json.loads(request.body.decode('utf-8') or '{}')
        except (ValueError, UnicodeDecodeError):
            payload = {}
        raw_code = payload.get('code', '')
    else:
        raw_code = request.POST.get('code', '')

    code = _normalize_pickup_code(raw_code if isinstance(raw_code, str) else '')
    if not PICKUP_CODE_RE.match(code):
        return JsonResponse({'error': 'Enter a valid 6-digit code.'}, status=400)

    bundle = _get_active_bundle_by_pickup_code(code)
    if not bundle:
        _record_pickup_failure(request)
        return JsonResponse(
            {'error': 'No active transfer found for that 6-digit code. It may have expired.'},
            status=404,
        )

    return JsonResponse({
        'token': bundle.token,
        'share_url': reverse('photos_app:share_detail', args=[bundle.token]),
    })


@require_GET
def receive_by_code(request: HttpRequest) -> HttpResponse:
    purge_expired_files()
    if _is_pickup_rate_limited(request):
        return render(
            request,
            'index.html',
            _build_index_context(
                pickup_error='Too many invalid attempts. Please wait a minute and try again.'
            ),
            status=429,
        )

    code = _normalize_pickup_code(request.GET.get('code', ''))
    if not PICKUP_CODE_RE.match(code):
        return render(
            request,
            'index.html',
            _build_index_context(pickup_error='Please enter a 6-digit receive code.'),
            status=400,
        )

    bundle = _get_active_bundle_by_pickup_code(code)
    if not bundle:
        _record_pickup_failure(request)
        return render(
            request,
            'index.html',
            _build_index_context(
                pickup_error='No active transfer found for that 6-digit code. It may have expired.'
            ),
            status=404,
        )

    return redirect('photos_app:share_detail', token=bundle.token)


@require_GET
def share_detail(request: HttpRequest, token: str) -> HttpResponse:
    bundle = _get_active_bundle_or_none(token)
    if not bundle:
        return _render_expired(request)

    is_text = bundle.is_text
    files = [] if is_text else list(bundle.files.all())
    is_batch = not is_text and len(files) > 1
    single_file = files[0] if (not is_text and len(files) == 1) else None

    file_entries = []
    image_entries = []
    for item in files:
        entry = {
            'token': item.token,
            'original_name': item.original_name,
            'content_type': item.content_type,
            'formatted_size': item.formatted_size,
            'is_image': item.is_image,
            'preview_url': reverse('photos_app:preview_bundle_file', args=[bundle.token, item.token])
            if item.is_image
            else '',
            'download_url': reverse('photos_app:download_single_file', args=[bundle.token, item.token]),
        }
        file_entries.append(entry)
        if item.is_image:
            image_entries.append(entry)

    share_url = request.build_absolute_uri(reverse('photos_app:share_detail', args=[token]))
    response = render(
        request,
        'share.html',
        {
            'bundle': bundle,
            'shared_file': single_file,
            'is_text': is_text,
            'is_batch': is_batch,
            'file_entries': file_entries,
            'image_entries': image_entries,
            'file_count': len(files),
            'share_url': share_url,
            'download_url': reverse('photos_app:download_file', args=[token]),
            'reveal_url': reverse('photos_app:reveal_text', args=[token]) if is_text else '',
            'preview_url': file_entries[0]['preview_url'] if (single_file and single_file.is_image) else '',
            'qr_url': reverse('photos_app:qr_code', args=[token]),
            'delete_url': reverse('photos_app:delete_file', args=[token]),
            'can_delete': _can_delete_token(request, token),
            'remaining_seconds': bundle.remaining_seconds,
            'total_lifetime_seconds': bundle.total_lifetime_seconds,
        },
    )
    response['Cache-Control'] = 'no-store'
    return response


@require_POST
def reveal_text(request: HttpRequest, token: str) -> JsonResponse:
    """Atomically reveal and burn a one-time text snippet."""
    bundle = _get_active_bundle_or_none(token)
    if not bundle or not bundle.is_text:
        return JsonResponse(
            {'error': 'This text snippet has expired or was already viewed.'},
            status=410,
        )

    now = timezone.now()
    if bundle.burn_after_download:
        with transaction.atomic():
            claimed = SharedBundle.objects.filter(
                pk=bundle.pk,
                kind=SharedBundle.KIND_TEXT,
                expires_at__gt=now,
                download_count=0,
            ).update(download_count=1)
            if claimed == 0:
                return JsonResponse(
                    {'error': 'This one-time text snippet has already been viewed.'},
                    status=410,
                )
            text_content = bundle.text_content
            title = bundle.display_title
            SharedBundle.objects.filter(pk=bundle.pk).delete()
        return JsonResponse({
            'title': title,
            'text_content': text_content,
            'burned': True,
        })

    return JsonResponse({
        'title': bundle.display_title,
        'text_content': bundle.text_content,
        'burned': False,
    })


@require_GET
def download_file(request: HttpRequest, token: str) -> HttpResponse:
    """Download single file directly, text snippet as .txt, or batch as ZIP."""
    bundle = _get_active_bundle_or_none(token)
    if not bundle:
        return _render_expired(request)

    now = timezone.now()

    if bundle.is_text:
        if bundle.burn_after_download:
            with transaction.atomic():
                claimed = SharedBundle.objects.filter(
                    pk=bundle.pk,
                    kind=SharedBundle.KIND_TEXT,
                    expires_at__gt=now,
                    download_count=0,
                ).update(download_count=1)
                if claimed == 0:
                    return _render_expired(request, reason='burned')
                text_bytes = bundle.text_content.encode('utf-8')
                raw_name = bundle.text_title.strip() or f'cloudmee-{bundle.token[:8]}'
                SharedBundle.objects.filter(pk=bundle.pk).delete()
        else:
            SharedBundle.objects.filter(pk=bundle.pk).update(download_count=F('download_count') + 1)
            text_bytes = bundle.text_content.encode('utf-8')
            raw_name = bundle.text_title.strip() or f'cloudmee-{bundle.token[:8]}'

        safe_stem = re.sub(r'[^a-zA-Z0-9._ -]+', '_', raw_name).strip(' ._') or 'snippet'
        filename = safe_stem if safe_stem.lower().endswith('.txt') else f'{safe_stem}.txt'
        response = FileResponse(
            io.BytesIO(text_bytes),
            as_attachment=True,
            filename=filename,
            content_type='text/plain; charset=utf-8',
        )
        response['Cache-Control'] = 'no-store, no-cache, must-revalidate'
        response['X-Content-Type-Options'] = 'nosniff'
        return response

    files = list(bundle.files.all())
    if not files:
        bundle.delete()
        return _render_expired(request)

    burn_pk: int | None = None
    if bundle.burn_after_download:
        with transaction.atomic():
            claimed = SharedBundle.objects.filter(
                pk=bundle.pk,
                expires_at__gt=now,
                download_count=0,
            ).update(download_count=1)
        if claimed == 0:
            return _render_expired(request, reason='burned')
        burn_pk = bundle.pk
    else:
        SharedBundle.objects.filter(pk=bundle.pk).update(download_count=F('download_count') + 1)

    if len(files) == 1:
        response = _stream_single_file(files[0], burn_bundle_pk=burn_pk)
        if response is None:
            bundle.delete()
            return _render_expired(request)
        return response

    zip_path = _build_bundle_zip(files)
    try:
        zip_handle = open(zip_path, 'rb')
    except OSError:
        if os.path.exists(zip_path):
            os.remove(zip_path)
        return _render_expired(request)

    wrapper = CleanupOnCloseFileWrapper(
        zip_handle,
        unlink_paths=[zip_path],
        delete_bundle_pk=burn_pk,
    )
    response = FileResponse(
        wrapper,
        as_attachment=True,
        filename=f'cloudmee-{bundle.token[:8]}-{len(files)}-files.zip',
        content_type='application/zip',
    )
    response['Cache-Control'] = 'no-store, no-cache, must-revalidate'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@require_GET
def download_single_file(request: HttpRequest, token: str, file_token: str) -> HttpResponse:
    """Download an individual file inside a bundle."""
    bundle = _get_active_bundle_or_none(token)
    if not bundle or bundle.is_text:
        return _render_expired(request)

    shared_file = bundle.files.filter(token=file_token).first()
    if not shared_file:
        return _render_expired(request)

    if bundle.burn_after_download:
        if bundle.files.count() > 1:
            return redirect('photos_app:download_file', token=bundle.token)

        with transaction.atomic():
            claimed = SharedBundle.objects.filter(
                pk=bundle.pk,
                expires_at__gt=timezone.now(),
                download_count=0,
            ).update(download_count=1)
        if claimed == 0:
            return _render_expired(request, reason='burned')

        response = _stream_single_file(shared_file, burn_bundle_pk=bundle.pk)
        if response is None:
            bundle.delete()
            return _render_expired(request)
        return response

    SharedBundle.objects.filter(pk=bundle.pk).update(download_count=F('download_count') + 1)
    response = _stream_single_file(shared_file)
    if response is None:
        return _render_expired(request)
    return response


def _serve_image_preview(shared_file: SharedFile | None) -> HttpResponse:
    if not shared_file or not shared_file.is_image:
        return HttpResponse(status=404)

    if not shared_file.file or not shared_file.file.storage.exists(shared_file.file.name):
        return HttpResponse(status=404)

    try:
        file_handle = shared_file.file.open('rb')
    except OSError:
        return HttpResponse(status=404)

    response = FileResponse(file_handle, content_type=shared_file.content_type)
    response['Cache-Control'] = 'no-store'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@require_GET
def preview_file(request: HttpRequest, token: str) -> HttpResponse:
    bundle = _get_active_bundle_or_none(token)
    if not bundle or bundle.is_text:
        return HttpResponse(status=404)
    first_file = bundle.files.first()
    return _serve_image_preview(first_file)


@require_GET
def preview_bundle_file(request: HttpRequest, token: str, file_token: str) -> HttpResponse:
    bundle = _get_active_bundle_or_none(token)
    if not bundle or bundle.is_text:
        return HttpResponse(status=404)
    shared_file = bundle.files.filter(token=file_token).first()
    return _serve_image_preview(shared_file)


@require_GET
def qr_code(request: HttpRequest, token: str) -> HttpResponse:
    bundle = _get_active_bundle_or_none(token)
    if not bundle:
        return HttpResponse(status=410)

    share_url = request.build_absolute_uri(reverse('photos_app:share_detail', args=[token]))
    qr = segno.make(share_url, error='m')
    buffer = io.BytesIO()
    qr.save(buffer, kind='svg', scale=6, border=2, dark='#1e293b', light='#ffffff', xmldecl=False)
    response = HttpResponse(buffer.getvalue(), content_type='image/svg+xml')
    response['Cache-Control'] = 'no-store'
    return response


@require_POST
def delete_file(request: HttpRequest, token: str) -> JsonResponse:
    if not _can_delete_token(request, token):
        return JsonResponse({'error': 'You do not have permission to delete this transfer.'}, status=403)

    bundle = SharedBundle.objects.filter(token=token).first()
    if bundle:
        bundle.delete()

    owned = [t for t in request.session.get(OWNED_TOKENS_SESSION_KEY, []) if t != token]
    request.session[OWNED_TOKENS_SESSION_KEY] = owned
    request.session.modified = True
    return JsonResponse({'deleted': True})
