from django.urls import path

from . import views_public

app_name = "site"

urlpatterns = [
    path("", views_public.home, name="home"),
    path("packages/", views_public.packages, name="packages"),
    path("services/", views_public.services, name="services"),
    path("about/", views_public.about, name="about"),
    path("contact/", views_public.contact, name="contact"),
]
