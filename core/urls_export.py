from django.urls import path

from . import views_export as v

app_name = "export"

urlpatterns = [
    path("customers.csv", v.customers_csv, name="customers"),
    path("payments.csv", v.payments_csv, name="payments"),
]
