from django.urls import path

from . import views_team as v

app_name = "team"

urlpatterns = [
    path("", v.team_list, name="list"),
    path("add/", v.team_add, name="add"),
    path("<int:pk>/role/", v.team_edit, name="edit"),
    path("<int:pk>/toggle/", v.team_toggle, name="toggle"),
    path("<int:pk>/password/", v.team_password, name="password"),
]
