from django.urls import path

from . import views_platform as v

app_name = "platform"

urlpatterns = [
    path("", v.dashboard, name="dashboard"),
    path("tenants/", v.tenant_list, name="tenant_list"),
    path("tenants/new/", v.tenant_create, name="tenant_create"),
    path("tenants/<uuid:pk>/administrators/new/", v.administrator_create, name="administrator_create"),
    path("tenants/<uuid:pk>/", v.tenant_detail, name="tenant_detail"),
    path("tenants/<uuid:pk>/action/<str:action>/", v.tenant_action, name="tenant_action"),
    path("tenants/<uuid:pk>/domains/add/", v.domain_add, name="domain_add"),
    path("tenants/<uuid:pk>/subscription/", v.subscription_assign, name="subscription_assign"),
    path("domains/<int:pk>/toggle-verified/", v.domain_toggle, name="domain_toggle"),
    path("tenants/<uuid:pk>/payment/", v.payment_record, name="payment_record"),
    path("plans/", v.plan_list, name="plan_list"),
    path("plans/new/", v.plan_edit, name="plan_new"),
    path("plans/<int:pk>/edit/", v.plan_edit, name="plan_edit"),
    path("billing/mpesa/", v.mpesa_settings, name="mpesa_settings"),
]
