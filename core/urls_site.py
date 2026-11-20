from django.urls import path

from . import views_account, views_public

app_name = "site"

urlpatterns = [
    path("", views_public.home, name="home"),
    path("packages/", views_public.packages, name="packages"),
    path("services/", views_public.services, name="services"),
    path("about/", views_public.about, name="about"),
    path("contact/", views_public.contact, name="contact"),
    path("login/", views_account.login_view, name="login"),
    path("logout/", views_account.logout_view, name="logout"),
    path("app/", views_account.app_home, name="app_home"),
]
