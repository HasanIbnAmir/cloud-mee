from django.contrib import admin

from .models import SharedBundle, SharedFile


class SharedFileInline(admin.TabularInline):
    model = SharedFile
    extra = 0
    readonly_fields = ('token', 'original_name', 'content_type', 'size_bytes', 'created_at')


@admin.register(SharedBundle)
class SharedBundleAdmin(admin.ModelAdmin):
    list_display = (
        'token',
        'formatted_pickup_code',
        'kind',
        'display_title',
        'file_count',
        'formatted_total_size',
        'created_at',
        'expires_at',
        'burn_after_download',
        'download_count',
        'is_expired',
    )
    list_filter = ('kind', 'burn_after_download', 'created_at', 'expires_at')
    search_fields = ('token', 'pickup_code', 'text_title', 'files__original_name')
    readonly_fields = ('token', 'pickup_code', 'created_at', 'download_count')
    inlines = [SharedFileInline]


@admin.register(SharedFile)
class SharedFileAdmin(admin.ModelAdmin):
    list_display = ('original_name', 'token', 'bundle', 'formatted_size', 'content_type', 'created_at')
    search_fields = ('original_name', 'token', 'bundle__token', 'bundle__pickup_code')
    readonly_fields = ('token', 'created_at', 'size_bytes')
