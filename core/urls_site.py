from django.urls import path

from . import (
    views_account,
    views_audit,
    views_backup,
    views_customers,
    views_customer_fields,
    views_integrations,
    views_messaging,
    views_features,
    views_hotspot,
    views_network,
    views_packages,
    views_payments,
    views_public,
    views_reports,
    views_settings,
    views_vouchers,
    views_wireless,
)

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
    path("app/reports/daily/", views_reports.daily_report, name="daily_report"),
    path("app/reports/period/", views_reports.period_report, name="period_report"),
    path("app/reports/activations/", views_reports.activation_history, name="activation_history"),
    path("app/reports/overdue/", views_reports.overdue_customers, name="overdue_customers"),
    path("app/settings/", views_settings.tenant_settings, name="tenant_settings"),
    path("app/settings/payment/", views_integrations.payment_setup, name="payment_setup"),
    path(
        "app/settings/payment/test/",
        views_integrations.test_mpesa_connection,
        name="test_mpesa_connection",
    ),
    path("app/settings/messaging/", views_integrations.messaging_setup, name="messaging_setup"),
    path("app/settings/notifications/", views_integrations.notification_settings, name="notification_settings"),
    path("app/system/logs/", views_audit.system_logs, name="system_logs"),
    path("app/system/backup/", views_backup.backup_restore, name="backup_restore"),
    path("app/system/backup/download/", views_backup.download_tenant_backup, name="download_tenant_backup"),
    path("app/messages/single/", views_messaging.single_message, name="single_message"),
    path("app/messages/bulk/", views_messaging.bulk_message, name="bulk_message"),
    path("app/messages/logs/", views_messaging.message_logs, name="message_logs"),
    path("app/customer-fields/", views_customer_fields.customer_fields, name="customer_fields"),
    path(
        "app/customer-fields/<int:field_id>/toggle/",
        views_customer_fields.customer_field_toggle,
        name="customer_field_toggle",
    ),
    path("app/vouchers/", views_vouchers.voucher_list, name="voucher_list"),
    path("app/vouchers/refill/", views_vouchers.voucher_refill, name="voucher_refill"),
    path(
        "app/vouchers/<int:voucher_id>/",
        views_vouchers.voucher_detail,
        name="voucher_detail",
    ),
    path(
        "app/vouchers/<int:voucher_id>/retry-sync/",
        views_vouchers.voucher_retry_sync,
        name="voucher_retry_sync",
    ),
    path("app/network/online/<slug:service_type>/", views_network.online_clients, name="online_clients"),
    path("app/network/ip-pools/", views_network.ip_pools, name="ip_pools"),
    path("app/network/router-monitor/", views_network.router_monitor, name="router_monitor"),
    path("app/network/wireless/", views_wireless.wireless_settings, name="wireless_settings"),
    path("app/network/bandwidth/", views_network.bandwidth_profiles, name="bandwidth_profiles"),
    path("app/preview/<slug:feature>/", views_features.feature_preview, name="feature_preview"),
    path("app/hotspot/settings/", views_hotspot.hotspot_settings, name="hotspot_settings"),
    path("app/hotspot/login-page/preview/", views_hotspot.hotspot_login_preview, name="hotspot_login_preview"),
    path("app/hotspot/login-page/download/", views_hotspot.hotspot_login_download, name="hotspot_login_download"),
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
