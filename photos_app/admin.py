from django.contrib import admin
from django.urls import reverse
from django.utils.html import format_html

from .models import SharedBundle, SharedFile


class SharedFileInline(admin.TabularInline):
    model = SharedFile
    extra = 0
    can_delete = True
    fields = ('original_name', 'formatted_size', 'content_type', 'preview_thumb', 'download_link', 'created_at')
    readonly_fields = ('original_name', 'formatted_size', 'content_type', 'preview_thumb', 'download_link', 'created_at')

    def has_add_permission(self, request, obj=None):
        return False

    @admin.display(description='Preview')
    def preview_thumb(self, obj: SharedFile):
        if not obj or not obj.pk:
            return '-'
        if obj.is_image and not obj.bundle.is_expired:
            url = reverse('photos_app:preview_bundle_file', args=[obj.bundle.token, obj.token])
            return format_html(
                '<a href="{}" target="_blank" rel="noopener noreferrer">'
                '<img src="{}" style="height:48px;width:48px;object-fit:cover;border-radius:6px;border:1px solid #cbd5e1;" alt="preview">'
                '</a>',
                url,
                url,
            )
        return '-'

    @admin.display(description='Download')
    def download_link(self, obj: SharedFile):
        if not obj or not obj.pk:
            return '-'
        if obj.bundle.is_expired:
            return 'Expired'
        url = reverse('photos_app:download_single_file', args=[obj.bundle.token, obj.token])
        return format_html('<a href="{}" target="_blank" rel="noopener noreferrer">Download</a>', url)


@admin.register(SharedBundle)
class SharedBundleAdmin(admin.ModelAdmin):
    list_display = (
        'formatted_pickup_code',
        'kind',
        'display_title',
        'file_count',
        'formatted_total_size',
        'expires_at',
        'burn_after_download',
        'is_expired',
        'open_share_page',
    )
    list_filter = ('kind', 'burn_after_download', 'created_at', 'expires_at')
    search_fields = ('token', 'pickup_code', 'text_title', 'files__original_name')
    readonly_fields = (
        'token',
        'pickup_code',
        'formatted_pickup_code',
        'created_at',
        'download_count',
        'open_share_page',
        'download_all_link',
    )
    fields = (
        'formatted_pickup_code',
        'token',
        'kind',
        'open_share_page',
        'download_all_link',
        'text_title',
        'text_content',
        'burn_after_download',
        'download_count',
        'created_at',
        'expires_at',
    )
    inlines = [SharedFileInline]

    @admin.display(description='Share Page')
    def open_share_page(self, obj: SharedBundle):
        if not obj or not obj.pk:
            return '-'
        if obj.is_expired:
            return 'Expired'
        url = reverse('photos_app:share_detail', args=[obj.token])
        return format_html('<a href="{}" target="_blank" rel="noopener noreferrer">Open Page</a>', url)

    @admin.display(description='Download')
    def download_all_link(self, obj: SharedBundle):
        if not obj or not obj.pk:
            return '-'
        if obj.is_expired:
            return 'Expired'
        url = reverse('photos_app:download_file', args=[obj.token])
        label = 'Download All (ZIP)' if obj.is_batch else 'Download'
        return format_html('<a href="{}" target="_blank" rel="noopener noreferrer">{}</a>', url, label)


@admin.register(SharedFile)
class SharedFileAdmin(admin.ModelAdmin):
    list_display = (
        'original_name',
        'bundle_code',
        'formatted_size',
        'content_type',
        'preview_thumb',
        'download_link',
        'created_at',
    )
    search_fields = ('original_name', 'token', 'bundle__token', 'bundle__pickup_code')
    fields = (
        'original_name',
        'bundle',
        'token',
        'content_type',
        'formatted_size',
        'created_at',
        'preview_large',
        'download_link',
        'share_page_link',
    )
    readonly_fields = (
        'original_name',
        'bundle',
        'token',
        'content_type',
        'formatted_size',
        'created_at',
        'preview_large',
        'download_link',
        'share_page_link',
    )

    def has_add_permission(self, request):
        return False

    @admin.display(description='6-Digit Code')
    def bundle_code(self, obj: SharedFile):
        return obj.bundle.formatted_pickup_code if obj.bundle_id else '-'

    @admin.display(description='Preview')
    def preview_thumb(self, obj: SharedFile):
        if not obj or not obj.pk or not obj.is_image or obj.bundle.is_expired:
            return '-'
        url = reverse('photos_app:preview_bundle_file', args=[obj.bundle.token, obj.token])
        return format_html(
            '<a href="{}" target="_blank" rel="noopener noreferrer">'
            '<img src="{}" style="height:40px;width:40px;object-fit:cover;border-radius:5px;border:1px solid #cbd5e1;" alt="preview">'
            '</a>',
            url,
            url,
        )

    @admin.display(description='Image Preview')
    def preview_large(self, obj: SharedFile):
        if not obj or not obj.pk or not obj.is_image or obj.bundle.is_expired:
            return 'No image preview available'
        url = reverse('photos_app:preview_bundle_file', args=[obj.bundle.token, obj.token])
        return format_html(
            '<a href="{}" target="_blank" rel="noopener noreferrer">'
            '<img src="{}" style="max-height:280px;max-width:100%;border-radius:8px;border:1px solid #cbd5e1;" alt="preview">'
            '</a>',
            url,
            url,
        )

    @admin.display(description='Download File')
    def download_link(self, obj: SharedFile):
        if not obj or not obj.pk or obj.bundle.is_expired:
            return 'Expired'
        url = reverse('photos_app:download_single_file', args=[obj.bundle.token, obj.token])
        return format_html('<a href="{}" target="_blank" rel="noopener noreferrer">Download File</a>', url)

    @admin.display(description='Share Page')
    def share_page_link(self, obj: SharedFile):
        if not obj or not obj.pk or obj.bundle.is_expired:
            return 'Expired'
        url = reverse('photos_app:share_detail', args=[obj.bundle.token])
        return format_html('<a href="{}" target="_blank" rel="noopener noreferrer">Open Share Page</a>', url)
