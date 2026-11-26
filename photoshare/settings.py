"""
Django settings for Cloud Mee (photoshare) project.
Modernized for Django 5.2+ and Python 3.12+.
"""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv(env_path: Path) -> None:
    """Load simple KEY=VALUE pairs from a local .env file if present."""
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding='utf-8').splitlines():
        line = raw_line.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        key, value = line.split('=', 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            os.environ.setdefault(key, value)


_load_dotenv(BASE_DIR / '.env')


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {'1', 'true', 'yes', 'on'}


DEBUG = _env_bool('DJANGO_DEBUG', True)

SECRET_KEY = os.environ.get('DJANGO_SECRET_KEY')
if not SECRET_KEY:
    if DEBUG:
        SECRET_KEY = 'django-insecure-local-dev-only-change-in-production'
    else:
        raise RuntimeError('DJANGO_SECRET_KEY environment variable must be set when DEBUG is False.')

ALLOWED_HOSTS = [
    host.strip()
    for host in os.environ.get('DJANGO_ALLOWED_HOSTS', '127.0.0.1,localhost').split(',')
    if host.strip()
]

CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in os.environ.get('DJANGO_CSRF_TRUSTED_ORIGINS', '').split(',')
    if origin.strip()
]

# Auto-detect Render deployment domain if running on Render
RENDER_EXTERNAL_HOSTNAME = os.environ.get('RENDER_EXTERNAL_HOSTNAME', '').strip()
if RENDER_EXTERNAL_HOSTNAME:
    if RENDER_EXTERNAL_HOSTNAME not in ALLOWED_HOSTS:
        ALLOWED_HOSTS.append(RENDER_EXTERNAL_HOSTNAME)
    _render_origin = f'https://{RENDER_EXTERNAL_HOSTNAME}'
    if _render_origin not in CSRF_TRUSTED_ORIGINS:
        CSRF_TRUSTED_ORIGINS.append(_render_origin)

if DEBUG:
    # Allow ngrok tunnel domains automatically during local development
    for _ngrok_host in ('.ngrok-free.app', '.ngrok-free.dev', '.ngrok.app', '.ngrok.io'):
        if _ngrok_host not in ALLOWED_HOSTS:
            ALLOWED_HOSTS.append(_ngrok_host)
    for _ngrok_origin in (
        'https://*.ngrok-free.app',
        'https://*.ngrok-free.dev',
        'https://*.ngrok.app',
        'https://*.ngrok.io',
    ):
        if _ngrok_origin not in CSRF_TRUSTED_ORIGINS:
            CSRF_TRUSTED_ORIGINS.append(_ngrok_origin)

SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
USE_X_FORWARDED_HOST = True
if not DEBUG:
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True


# Application definition

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'photos_app.apps.PhotosAppConfig',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    *([] if DEBUG else ['whitenoise.middleware.WhiteNoiseMiddleware']),
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'photoshare.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'photoshare.wsgi.application'
ASGI_APPLICATION = 'photoshare.asgi.application'


# Database

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': BASE_DIR / 'db.sqlite3',
    }
}


# Password validation

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]


# Internationalization

LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'UTC'
USE_I18N = True
USE_TZ = True


# Static & Media files

STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
STATICFILES_DIRS = [BASE_DIR / 'static']

STORAGES = {
    'default': {
        'BACKEND': 'django.core.files.storage.FileSystemStorage',
    },
    'staticfiles': {
        'BACKEND': 'whitenoise.storage.CompressedManifestStaticFilesStorage'
        if not DEBUG
        else 'django.contrib.staticfiles.storage.StaticFilesStorage',
    },
}

MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'


# Cloud Mee application settings

CLOUDMEE_MAX_UPLOAD_MB = int(os.environ.get('CLOUDMEE_MAX_UPLOAD_MB', '100'))
CLOUDMEE_MAX_UPLOAD_BYTES = CLOUDMEE_MAX_UPLOAD_MB * 1024 * 1024
CLOUDMEE_MAX_FILES_PER_UPLOAD = int(os.environ.get('CLOUDMEE_MAX_FILES_PER_UPLOAD', '25'))
CLOUDMEE_MAX_TEXT_CHARS = int(os.environ.get('CLOUDMEE_MAX_TEXT_CHARS', '200000'))
CLOUDMEE_PICKUP_RATE_LIMIT = int(os.environ.get('CLOUDMEE_PICKUP_RATE_LIMIT', '15'))
CLOUDMEE_DEFAULT_EXPIRY_MINUTES = int(os.environ.get('CLOUDMEE_DEFAULT_EXPIRY_MINUTES', '10'))
CLOUDMEE_ALLOWED_EXPIRY_MINUTES = (5, 10, 30, 60)
CLOUDMEE_CLEANUP_INTERVAL_SECONDS = int(os.environ.get('CLOUDMEE_CLEANUP_INTERVAL_SECONDS', '30'))
CLOUDMEE_ENABLE_BACKGROUND_CLEANUP = _env_bool('CLOUDMEE_ENABLE_BACKGROUND_CLEANUP', True)

# Enforce upload size limits at the Django layer too (slight headroom for multipart metadata)
DATA_UPLOAD_MAX_MEMORY_SIZE = CLOUDMEE_MAX_UPLOAD_BYTES + (5 * 1024 * 1024)
DATA_UPLOAD_MAX_NUMBER_FILES = max(100, CLOUDMEE_MAX_FILES_PER_UPLOAD + 10)
FILE_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024  # Stream files > 5 MB to temp files on disk

# Security headers
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = 'same-origin'
X_FRAME_OPTIONS = 'DENY'

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'
