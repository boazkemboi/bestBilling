"""URL configuration for bestBilling project."""
from django.contrib import admin
from django.urls import path, include

urlpatterns = [
    path('', include('core.urls_site')),
    path('platform/', include('core.urls_platform')),
    path('admin/', admin.site.urls),
    path('api/', include('core.urls')),
    path('billing/', include('billing.urls')),
]
