"""Root URL configuration for Cloud Mee."""

from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', include('photos_app.urls')),
]
