from django.urls import path

from . import views

app_name = 'photos_app'

urlpatterns = [
    path('', views.index, name='index'),
    path('receive/', views.receive_by_code, name='receive_by_code'),
    path('api/upload/', views.upload_file, name='upload_file'),
    path('api/text/', views.upload_text, name='upload_text'),
    path('api/pickup/', views.pickup_lookup, name='pickup_lookup'),
    path('api/files/<str:token>/delete/', views.delete_file, name='delete_file'),
    path('s/<str:token>/', views.share_detail, name='share_detail'),
    path('s/<str:token>/download/', views.download_file, name='download_file'),
    path('s/<str:token>/reveal/', views.reveal_text, name='reveal_text'),
    path('s/<str:token>/preview/', views.preview_file, name='preview_file'),
    path('s/<str:token>/files/<str:file_token>/download/', views.download_single_file, name='download_single_file'),
    path('s/<str:token>/files/<str:file_token>/preview/', views.preview_bundle_file, name='preview_bundle_file'),
    path('s/<str:token>/qr/', views.qr_code, name='qr_code'),
]
