from __future__ import annotations

import io
import os
import shutil
import tempfile
import zipfile
from datetime import timedelta
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from photos_app.cleanup import purge_expired_files
from photos_app.models import SharedBundle, SharedFile


TINY_PNG = (
    b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01'
    b'\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0'
    b'\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82'
)


class CloudMeeTests(TestCase):
    def setUp(self):
        cache.clear()
        self.temp_media = tempfile.mkdtemp(prefix='cloudmee_test_media_')
        self.override = override_settings(
            MEDIA_ROOT=self.temp_media,
            CLOUDMEE_MAX_UPLOAD_MB=1,
            CLOUDMEE_MAX_UPLOAD_BYTES=1024 * 1024,
            CLOUDMEE_MAX_FILES_PER_UPLOAD=20,
            CLOUDMEE_MAX_TEXT_CHARS=500,
            CLOUDMEE_PICKUP_RATE_LIMIT=3,
            CLOUDMEE_ENABLE_BACKGROUND_CLEANUP=False,
        )
        self.override.enable()

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.temp_media, ignore_errors=True)

    def _upload_sample(
        self,
        client: Client | None = None,
        name: str = 'hello.txt',
        content: bytes = b'Hello Cloud Mee!',
        content_type: str = 'text/plain',
        extra_data: dict | None = None,
    ):
        client = client or self.client
        upload = SimpleUploadedFile(name, content, content_type=content_type)
        payload = {'files': [upload]}
        if extra_data:
            payload.update(extra_data)
        return client.post(reverse('photos_app:upload_file'), payload)

    def _upload_batch(
        self,
        file_specs: list[tuple[str, bytes, str]],
        client: Client | None = None,
        extra_data: dict | None = None,
    ):
        client = client or self.client
        uploads = [SimpleUploadedFile(name, content, content_type=ct) for name, content, ct in file_specs]
        payload = {'files': uploads}
        if extra_data:
            payload.update(extra_data)
        return client.post(reverse('photos_app:upload_file'), payload)

    def test_index_page_renders(self):
        res = self.client.get(reverse('photos_app:index'))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Cloud Mee')
        self.assertContains(res, '3 min')
        self.assertContains(res, '5 min')
        self.assertNotContains(res, '30 min')
        self.assertNotContains(res, '1 hour')
        self.assertContains(res, 'multiple')

    def test_single_upload_share_download_and_qr(self):
        res = self._upload_sample(name='../../report.txt', content=b'important data')
        self.assertEqual(res.status_code, 201)
        data = res.json()

        self.assertEqual(data['original_name'], 'report.txt')
        self.assertEqual(data['file_count'], 1)
        self.assertFalse(data['is_batch'])
        self.assertTrue(240 <= data['remaining_seconds'] <= 300)

        bundle = SharedBundle.objects.get(token=data['token'])
        shared = bundle.files.first()
        self.assertIsNotNone(shared)
        self.assertTrue(os.path.exists(shared.file.path))
        self.assertNotIn('report.txt', os.path.basename(shared.file.name))

        # Share detail page
        detail_res = self.client.get(reverse('photos_app:share_detail', args=[bundle.token]))
        self.assertEqual(detail_res.status_code, 200)
        self.assertContains(detail_res, 'report.txt')

        # QR code SVG
        qr_res = self.client.get(reverse('photos_app:qr_code', args=[bundle.token]))
        self.assertEqual(qr_res.status_code, 200)
        self.assertEqual(qr_res['Content-Type'], 'image/svg+xml')
        self.assertIn(b'<svg', qr_res.content)

        # Direct download streams single file directly (not a zip)
        dl_res = self.client.get(reverse('photos_app:download_file', args=[bundle.token]))
        self.assertEqual(dl_res.status_code, 200)
        self.assertIn('attachment;', dl_res['Content-Disposition'])
        self.assertEqual(dl_res['X-Content-Type-Options'], 'nosniff')
        self.assertIn('no-store', dl_res['Cache-Control'])
        body = b''.join(dl_res.streaming_content)
        dl_res.close()
        self.assertEqual(body, b'important data')

        bundle.refresh_from_db()
        self.assertEqual(bundle.download_count, 1)

        # Direct /media/ URL must NOT be exposed
        media_res = self.client.get(f'/media/{shared.file.name}')
        self.assertEqual(media_res.status_code, 404)

    def test_batch_upload_15_files_gallery_individual_and_zip_download(self):
        specs = [
            ('photo.png', TINY_PNG, 'image/png'),
            ('photo.png', TINY_PNG, 'image/png'),  # Duplicate filename to test ZIP deduplication
        ]
        for i in range(1, 14):
            specs.append((f'doc_{i}.txt', f'content {i}'.encode(), 'text/plain'))

        res = self._upload_batch(specs)
        self.assertEqual(res.status_code, 201)
        data = res.json()
        self.assertTrue(data['is_batch'])
        self.assertEqual(data['file_count'], 15)
        self.assertEqual(len(data['files']), 15)

        bundle = SharedBundle.objects.get(token=data['token'])
        self.assertEqual(bundle.files.count(), 15)

        # Share detail page shows gallery + Download All as ZIP
        detail_res = self.client.get(reverse('photos_app:share_detail', args=[bundle.token]))
        self.assertEqual(detail_res.status_code, 200)
        self.assertContains(detail_res, 'Download All as ZIP')
        self.assertContains(detail_res, 'Image Previews (2)')
        self.assertContains(detail_res, 'doc_13.txt')

        # Preview individual image in batch
        first_img = data['files'][0]
        prev_res = self.client.get(first_img['preview_url'])
        self.assertEqual(prev_res.status_code, 200)
        self.assertEqual(prev_res['Content-Type'], 'image/png')
        prev_res.close()

        # Download individual text file in batch
        third_file = data['files'][2]
        single_dl = self.client.get(third_file['download_url'])
        self.assertEqual(single_dl.status_code, 200)
        single_body = b''.join(single_dl.streaming_content)
        single_dl.close()
        self.assertEqual(single_body, b'content 1')

        # Download entire batch as ZIP
        zip_res = self.client.get(reverse('photos_app:download_file', args=[bundle.token]))
        self.assertEqual(zip_res.status_code, 200)
        self.assertEqual(zip_res['Content-Type'], 'application/zip')
        zip_bytes = b''.join(zip_res.streaming_content)
        zip_res.close()

        with zipfile.ZipFile(io.BytesIO(zip_bytes), 'r') as zf:
            names = zf.namelist()
            self.assertEqual(len(names), 15)
            self.assertIn('photo.png', names)
            self.assertIn('photo (2).png', names)
            self.assertEqual(zf.read('doc_13.txt'), b'content 13')
            self.assertEqual(zf.read('photo.png'), TINY_PNG)

    def test_batch_rejects_too_many_files_and_combined_size_limit(self):
        # Exceeds max files (20 in test override)
        too_many = [(f'f{i}.txt', b'a', 'text/plain') for i in range(21)]
        res_many = self._upload_batch(too_many)
        self.assertEqual(res_many.status_code, 400)
        self.assertIn('20 files', res_many.json()['error'])

        # Combined size exceeds 1 MB limit across 3 files
        chunk = b'x' * (400 * 1024)
        res_big = self._upload_batch([
            ('a.bin', chunk, 'application/octet-stream'),
            ('b.bin', chunk, 'application/octet-stream'),
            ('c.bin', chunk, 'application/octet-stream'),
        ])
        self.assertEqual(res_big.status_code, 413)

    def test_batch_burn_after_download_deletes_all_files_after_zip_download(self):
        res = self._upload_batch(
            [
                ('one.txt', b'first secret', 'text/plain'),
                ('two.txt', b'second secret', 'text/plain'),
                ('pic.png', TINY_PNG, 'image/png'),
            ],
            extra_data={'burn_after_download': '1'},
        )
        self.assertEqual(res.status_code, 201)
        token = res.json()['token']
        bundle = SharedBundle.objects.get(token=token)
        disk_paths = [f.file.path for f in bundle.files.all()]
        self.assertTrue(all(os.path.exists(p) for p in disk_paths))

        # First ZIP download succeeds
        dl1 = self.client.get(reverse('photos_app:download_file', args=[token]))
        self.assertEqual(dl1.status_code, 200)
        zip_bytes = b''.join(dl1.streaming_content)
        dl1.close()

        with zipfile.ZipFile(io.BytesIO(zip_bytes), 'r') as zf:
            self.assertEqual(sorted(zf.namelist()), ['one.txt', 'pic.png', 'two.txt'])

        # All files and DB records are gone immediately after response close
        self.assertFalse(SharedBundle.objects.filter(token=token).exists())
        self.assertEqual(SharedFile.objects.filter(bundle_id=bundle.pk).count(), 0)
        for p in disk_paths:
            self.assertFalse(os.path.exists(p))

        # Second download returns 410 Gone
        dl2 = self.client.get(reverse('photos_app:download_file', args=[token]))
        self.assertEqual(dl2.status_code, 410)

    def test_custom_expiry_and_invalid_fallback(self):
        res_3 = self._upload_sample(extra_data={'expiry_minutes': '3'})
        self.assertEqual(res_3.status_code, 201)
        self.assertTrue(150 <= res_3.json()['remaining_seconds'] <= 180)

        res_5 = self._upload_sample(extra_data={'expiry_minutes': '5'})
        self.assertEqual(res_5.status_code, 201)
        self.assertTrue(270 <= res_5.json()['remaining_seconds'] <= 300)

        # Disallowed values like 10 or 30 fall back to default 5 min
        res_bad = self._upload_sample(extra_data={'expiry_minutes': '30'})
        self.assertEqual(res_bad.status_code, 201)
        self.assertTrue(270 <= res_bad.json()['remaining_seconds'] <= 300)

    def test_rejects_empty_and_oversized_files(self):
        empty_res = self._upload_sample(content=b'')
        self.assertEqual(empty_res.status_code, 400)

        big_res = self._upload_sample(content=b'x' * (1024 * 1024 + 10))
        self.assertEqual(big_res.status_code, 413)

    def test_expired_batch_is_blocked_and_all_files_deleted_on_access(self):
        res = self._upload_batch([
            ('a.txt', b'secret A', 'text/plain'),
            ('b.txt', b'secret B', 'text/plain'),
        ])
        token = res.json()['token']
        bundle = SharedBundle.objects.get(token=token)
        disk_paths = [f.file.path for f in bundle.files.all()]
        self.assertTrue(all(os.path.exists(p) for p in disk_paths))

        SharedBundle.objects.filter(pk=bundle.pk).update(
            expires_at=timezone.now() - timedelta(seconds=1)
        )

        dl_res = self.client.get(reverse('photos_app:download_file', args=[token]))
        self.assertEqual(dl_res.status_code, 410)
        self.assertFalse(SharedBundle.objects.filter(token=token).exists())
        for p in disk_paths:
            self.assertFalse(os.path.exists(p))

    def test_cleanup_service_and_management_command(self):
        active_res = self._upload_sample(name='keep.txt', content=b'keep me')
        expired_res = self._upload_batch([
            ('old1.txt', b'delete 1', 'text/plain'),
            ('old2.txt', b'delete 2', 'text/plain'),
        ])

        active = SharedBundle.objects.get(token=active_res.json()['token'])
        expired = SharedBundle.objects.get(token=expired_res.json()['token'])
        expired_paths = [f.file.path for f in expired.files.all()]

        SharedBundle.objects.filter(pk=expired.pk).update(
            expires_at=timezone.now() - timedelta(minutes=1)
        )

        out = StringIO()
        call_command('cleanup_expired_files', stdout=out)
        self.assertIn('Removed 1 expired file(s).', out.getvalue())
        self.assertFalse(SharedBundle.objects.filter(pk=expired.pk).exists())
        for p in expired_paths:
            self.assertFalse(os.path.exists(p))
        self.assertTrue(SharedBundle.objects.filter(pk=active.pk).exists())
        self.assertTrue(os.path.exists(active.files.first().file.path))
        self.assertEqual(purge_expired_files(), 0)

    def test_image_preview_only_allows_safe_raster_images(self):
        png_res = self._upload_sample(name='pixel.png', content=TINY_PNG, content_type='image/png')
        png_token = png_res.json()['token']
        preview_ok = self.client.get(reverse('photos_app:preview_file', args=[png_token]))
        self.assertEqual(preview_ok.status_code, 200)
        self.assertEqual(preview_ok['Content-Type'], 'image/png')
        preview_ok.close()

        # SVG must NOT be rendered inline via preview (XSS prevention)
        svg_res = self._upload_sample(
            name='icon.svg',
            content=b'<svg xmlns="http://www.w3.org/2000/svg"></svg>',
            content_type='image/svg+xml',
        )
        svg_token = svg_res.json()['token']
        preview_svg = self.client.get(reverse('photos_app:preview_file', args=[svg_token]))
        self.assertEqual(preview_svg.status_code, 404)

    def test_owner_can_delete_early_and_non_owner_is_forbidden(self):
        owner_client = Client()
        stranger_client = Client()

        res = self._upload_batch(
            [('a.txt', b'my 1', 'text/plain'), ('b.txt', b'my 2', 'text/plain')],
            client=owner_client,
        )
        token = res.json()['token']
        bundle = SharedBundle.objects.get(token=token)
        paths = [f.file.path for f in bundle.files.all()]

        forbid = stranger_client.post(reverse('photos_app:delete_file', args=[token]))
        self.assertEqual(forbid.status_code, 403)
        self.assertTrue(SharedBundle.objects.filter(token=token).exists())

        ok = owner_client.post(reverse('photos_app:delete_file', args=[token]))
        self.assertEqual(ok.status_code, 200)
        self.assertFalse(SharedBundle.objects.filter(token=token).exists())
        for p in paths:
            self.assertFalse(os.path.exists(p))

    def test_non_js_form_post_redirects_to_share_page(self):
        uploads = [
            SimpleUploadedFile('note1.txt', b'fallback 1', content_type='text/plain'),
            SimpleUploadedFile('note2.txt', b'fallback 2', content_type='text/plain'),
        ]
        res = self.client.post(reverse('photos_app:index'), {'files': uploads})
        self.assertEqual(res.status_code, 302)
        self.assertTrue(res['Location'].startswith('/s/'))

    def test_six_digit_pickup_code_lookup_and_rate_limit(self):
        res = self._upload_sample(name='via_code.txt', content=b'code payload')
        self.assertEqual(res.status_code, 201)
        data = res.json()
        code = data['pickup_code']
        self.assertRegex(code, r'^\d{6}$')
        self.assertEqual(data['formatted_pickup_code'], f'{code[:3]} {code[3:]}')

        # API lookup with spaced code
        lookup = self.client.post(
            reverse('photos_app:pickup_lookup'),
            data=f'{{"code": "{code[:3]} {code[3:]}"}}',
            content_type='application/json',
        )
        self.assertEqual(lookup.status_code, 200)
        self.assertEqual(lookup.json()['token'], data['token'])

        # Non-JS GET /receive/?code=... redirects to share page
        redir = self.client.get(reverse('photos_app:receive_by_code'), {'code': code})
        self.assertEqual(redir.status_code, 302)
        self.assertEqual(redir['Location'], reverse('photos_app:share_detail', args=[data['token']]))

        # Invalid format -> 400
        bad_fmt = self.client.post(
            reverse('photos_app:pickup_lookup'),
            data='{"code": "123"}',
            content_type='application/json',
        )
        self.assertEqual(bad_fmt.status_code, 400)

        # Rate limit after 3 failed lookups (test override = 3)
        wrong_code = '000000' if code != '000000' else '999999'
        for _ in range(3):
            miss = self.client.post(
                reverse('photos_app:pickup_lookup'),
                data=f'{{"code": "{wrong_code}"}}',
                content_type='application/json',
            )
            self.assertEqual(miss.status_code, 404)

        throttled = self.client.post(
            reverse('photos_app:pickup_lookup'),
            data=f'{{"code": "{wrong_code}"}}',
            content_type='application/json',
        )
        self.assertEqual(throttled.status_code, 429)

    def test_text_snippet_share_copy_download_and_limits(self):
        # Reject blank text
        blank = self.client.post(
            reverse('photos_app:upload_text'),
            data='{"text_content": "   "}',
            content_type='application/json',
        )
        self.assertEqual(blank.status_code, 400)

        # Reject text exceeding 500-char test limit
        too_long = self.client.post(
            reverse('photos_app:upload_text'),
            data=f'{{"text_content": "{"a" * 501}"}}',
            content_type='application/json',
        )
        self.assertEqual(too_long.status_code, 413)

        # Valid text snippet
        res = self.client.post(
            reverse('photos_app:upload_text'),
            data='{"text_title": "Wi-Fi Password", "text_content": "SSID: HomeNet\\nPass: 12345678", "expiry_minutes": "5"}',
            content_type='application/json',
        )
        self.assertEqual(res.status_code, 201)
        data = res.json()
        self.assertTrue(data['is_text'])
        self.assertEqual(data['display_title'], 'Wi-Fi Password')
        self.assertRegex(data['pickup_code'], r'^\d{6}$')

        # Share detail page shows the snippet and 6-digit code
        detail = self.client.get(reverse('photos_app:share_detail', args=[data['token']]))
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, 'Wi-Fi Password')
        self.assertContains(detail, 'Pass: 12345678')
        self.assertContains(detail, data['formatted_pickup_code'])

        # Download as .txt
        dl = self.client.get(reverse('photos_app:download_file', args=[data['token']]))
        self.assertEqual(dl.status_code, 200)
        self.assertIn('Wi-Fi Password.txt', dl['Content-Disposition'])
        body = b''.join(dl.streaming_content).decode('utf-8')
        dl.close()
        self.assertEqual(body, 'SSID: HomeNet\nPass: 12345678')

    def test_text_snippet_burn_after_reading_reveal_once(self):
        res = self.client.post(
            reverse('photos_app:upload_text'),
            data='{"text_title": "Secret Key", "text_content": "SUPER_SECRET_TOKEN_99", "burn_after_download": true}',
            content_type='application/json',
        )
        self.assertEqual(res.status_code, 201)
        token = res.json()['token']

        # GET share page does NOT leak the secret text (prevents chat link-preview burn)
        page = self.client.get(reverse('photos_app:share_detail', args=[token]))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, 'SUPER_SECRET_TOKEN_99')
        self.assertContains(page, 'Reveal One-Time Text')

        # POST reveal returns the secret and deletes it immediately
        reveal1 = self.client.post(reverse('photos_app:reveal_text', args=[token]))
        self.assertEqual(reveal1.status_code, 200)
        self.assertEqual(reveal1.json()['text_content'], 'SUPER_SECRET_TOKEN_99')
        self.assertTrue(reveal1.json()['burned'])
        self.assertFalse(SharedBundle.objects.filter(token=token).exists())

        # Second reveal and page load both return 410 Gone
        reveal2 = self.client.post(reverse('photos_app:reveal_text', args=[token]))
        self.assertEqual(reveal2.status_code, 410)
        page2 = self.client.get(reverse('photos_app:share_detail', args=[token]))
        self.assertEqual(page2.status_code, 410)

    def test_ensure_admin_command_and_admin_can_delete_any_transfer(self):
        User = get_user_model()
        old_user = os.environ.get('DJANGO_ADMIN_USERNAME')
        old_pass = os.environ.get('DJANGO_ADMIN_PASSWORD')
        try:
            os.environ['DJANGO_ADMIN_USERNAME'] = 'siteadmin'
            os.environ['DJANGO_ADMIN_PASSWORD'] = 'StrongTestPass!123'
            out = StringIO()
            call_command('ensure_admin', stdout=out)
            self.assertIn('Created admin user "siteadmin"', out.getvalue())

            admin_user = User.objects.get(username='siteadmin')
            self.assertTrue(admin_user.is_superuser)
            self.assertTrue(admin_user.is_staff)
            self.assertTrue(admin_user.check_password('StrongTestPass!123'))

            # Idempotent update on reboot
            os.environ['DJANGO_ADMIN_PASSWORD'] = 'UpdatedPass!456'
            out2 = StringIO()
            call_command('ensure_admin', stdout=out2)
            self.assertIn('Updated admin user "siteadmin"', out2.getvalue())
            admin_user.refresh_from_db()
            self.assertTrue(admin_user.check_password('UpdatedPass!456'))
        finally:
            if old_user is None:
                os.environ.pop('DJANGO_ADMIN_USERNAME', None)
            else:
                os.environ['DJANGO_ADMIN_USERNAME'] = old_user
            if old_pass is None:
                os.environ.pop('DJANGO_ADMIN_PASSWORD', None)
            else:
                os.environ['DJANGO_ADMIN_PASSWORD'] = old_pass

        # A regular user uploads a file
        uploader = Client()
        res = self._upload_sample(client=uploader, name='oops.txt', content=b'delete me please')
        token = res.json()['token']
        bundle = SharedBundle.objects.get(token=token)
        file_path = bundle.files.first().file.path

        # Logged-in admin sees Delete button and can delete it
        admin_client = Client()
        admin_client.force_login(admin_user)

        # Admin file detail page renders working download/share links (not broken /media/ links)
        shared_file = bundle.files.first()
        admin_file_page = admin_client.get(reverse('admin:photos_app_sharedfile_change', args=[shared_file.pk]))
        self.assertEqual(admin_file_page.status_code, 200)
        self.assertContains(
            admin_file_page,
            reverse('photos_app:download_single_file', args=[token, shared_file.token]),
        )
        self.assertNotContains(admin_file_page, '/media/uploads/')

        page = admin_client.get(reverse('photos_app:share_detail', args=[token]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'share-delete-btn')

        del_res = admin_client.post(reverse('photos_app:delete_file', args=[token]))
        self.assertEqual(del_res.status_code, 200)
        self.assertFalse(SharedBundle.objects.filter(token=token).exists())
        self.assertFalse(os.path.exists(file_path))
