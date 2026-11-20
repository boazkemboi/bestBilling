"""URL configuration for bestBilling project."""
from django.contrib import admin
from django.urls import path, include

urlpatterns = [
    path('app/team/', include('core.urls_team')),
    path('app/export/', include('core.urls_export')),
    path('app/sync/', include('core.urls_sync')),
    path('app/routers/', include('core.urls_routers')),
    path('', include('core.urls_site')),
    path('platform/', include('core.urls_platform')),
    path('admin/', admin.site.urls),
    path('api/', include('core.urls_protect')),
    path('api/', include('core.urls')),
    path('billing/', include('billing.urls')),
]
