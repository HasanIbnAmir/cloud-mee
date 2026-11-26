# Cloud Mee

Temporary file-sharing web app built with **Django 5.2**. Upload any file, share a short unguessable link or QR code, and the file is automatically and permanently deleted after **10 minutes** (or a custom expiry window / right after its first download).

## Features

- **6-Digit Receive Code** (SendAnywhere-style) — every transfer gets a short `482 917` code with brute-force rate limiting so anyone can open Cloud Mee on another device and type the 6 digits
- **Paste Screenshots with `Ctrl+V`** — press `Ctrl+V` anywhere on the upload page to instantly attach clipboard screenshots or files
- **Temporary Text / Code Snippet Mode** — switch to the **Text / Code** tab to share Wi-Fi passwords, links, or code snippets with one-click copy, `.txt` download, and optional burn-after-reading reveal
- **Automatic 10-minute deletion** (with selectable 5 min, 10 min, 30 min, or 1 hour expiry)
  - Background daemon cleanup thread sweeps expired files every 30 seconds
  - Strict expiry enforcement on every access (expired files are purged immediately and return `410 Gone`)
  - Manual management command: `python manage.py cleanup_expired_files`
- **One-time ("Delete after first download") links** — atomic race-safe claim and immediate removal after download
- **Modern responsive UI** — working drag-and-drop, real-time upload progress bar, live countdown timer, image preview, and built-in offline SVG QR code
- **Security hardening** — unguessable URL-safe share tokens, UUID filenames on disk (no direct `/media/` exposure), configurable file size limit (default 50 MB), safe `Content-Disposition: attachment` downloads, `X-Content-Type-Options: nosniff`, and environment-based settings

## Local Development Setup

```bash
# 1. Create and activate a virtual environment
python -m venv .venv
# Windows (PowerShell):
.\.venv\Scripts\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Run database migrations
python manage.py migrate

# 4. Start the local server
python manage.py runserver
```

Open **http://127.0.0.1:8000/** in your browser.

## Configuration (Optional `.env`)

Copy `.env.example` to `.env` to override defaults:

| Variable | Default | Description |
| --- | --- | --- |
| `DJANGO_DEBUG` | `True` | Enable/disable Django debug mode |
| `DJANGO_SECRET_KEY` | dev fallback | Secret key (required when `DJANGO_DEBUG=False`) |
| `DJANGO_ALLOWED_HOSTS` | `127.0.0.1,localhost` | Comma-separated allowed hosts |
| `CLOUDMEE_MAX_UPLOAD_MB` | `100` | Maximum total upload size per transfer in MB |
| `CLOUDMEE_MAX_FILES_PER_UPLOAD` | `25` | Maximum number of files per batch upload |
| `CLOUDMEE_DEFAULT_EXPIRY_MINUTES` | `10` | Default auto-delete timer in minutes |
| `CLOUDMEE_CLEANUP_INTERVAL_SECONDS` | `30` | Background cleanup sweep interval |

## Running Tests

```bash
python manage.py test
```

## Deploying to Render (Free Tier)

This repository includes a `render.yaml` Blueprint for one-click deployment on [Render](https://render.com):

1. Push this repo to GitHub.
2. On Render, choose **New + → Blueprint** (or **New + → Web Service**) and select `HasanIbnAmir/cloud-mee`.
3. Render automatically installs dependencies, runs `collectstatic`, generates `DJANGO_SECRET_KEY`, runs `migrate` on startup, and serves the app with Gunicorn + WhiteNoise.

