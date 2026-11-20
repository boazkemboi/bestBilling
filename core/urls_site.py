from django.urls import path

from . import views_account, views_customers, views_packages, views_payments, views_public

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
    path("app/payments/", views_payments.payment_list, name="payment_list"),
    path("app/payments/<int:payment_id>/", views_payments.payment_detail, name="payment_detail"),

    path("app/packages/", views_packages.package_list, name="package_list"),
    path("app/packages/new/", views_packages.package_create, name="package_create"),
    path(
        "app/packages/<int:package_id>/edit/",
        views_packages.package_edit,
        name="package_edit",
    ),
    path(
        "app/packages/<int:package_id>/toggle/",
        views_packages.package_toggle_status,
        name="package_toggle_status",
    ),


    path("app/customers/", views_customers.customer_list, name="customer_list"),
    path("app/customers/new/", views_customers.customer_create, name="customer_create"),
    path(
        "app/customers/<int:customer_id>/",
        views_customers.customer_detail,
        name="customer_detail",
    ),
    path(
        "app/customers/<int:customer_id>/edit/",
        views_customers.customer_edit,
        name="customer_edit",
    ),

    path(
        "app/customers/<int:customer_id>/activate/",
        views_customers.customer_activate,
        name="customer_activate",
    ),
]
