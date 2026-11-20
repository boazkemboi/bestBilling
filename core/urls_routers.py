from django.urls import path

from . import views_routers as v

app_name = "routers"

urlpatterns = [
    path("", v.router_list, name="list"),
    path("new/", v.router_create, name="create"),
    path("<int:pk>/edit/", v.router_edit, name="edit"),
    path("<int:pk>/test/", v.router_test, name="test"),
    path("<int:pk>/toggle/", v.router_toggle, name="toggle"),
]
