"""Superuser-only guards in front of the legacy global-router status pages."""
from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.urls import path

from . import views


def superuser_only(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path(), "/admin/login/")
        if not request.user.is_superuser:
            raise PermissionDenied
        return view(request, *args, **kwargs)
    return wrapper


urlpatterns = [
    path("mikrotik/", superuser_only(views.mikrotik_dashboard)),
    path("mikrotik-status/", superuser_only(views.mikrotik_status)),
]
