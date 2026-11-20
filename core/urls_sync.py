from django.urls import path

from . import views_sync as v

app_name = "sync"

urlpatterns = [
    path("", v.sync_monitor, name="monitor"),
    path("<int:pk>/retry/", v.sync_retry, name="retry"),
]
