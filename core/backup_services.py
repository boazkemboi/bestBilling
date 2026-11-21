import math
import re
import secrets
import uuid
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils.dateparse import parse_datetime
from django.utils import timezone

from tenants.models import Tenant

from .models import (
    Customer,
    HotspotPortalSettings,
    Package,
    Payment,
    Router,
    TenantCustomerField,
    TenantMessagingSettings,
    TenantMpesaSettings,
    TenantNotificationSettings,
    TenantVoucher,
)
from .router_validators import validate_router_target

SCHEMA_VERSION = 1
MAX_RECORDS = 5000


class BackupRestoreError(Exception):
    pass


def _iso(value):
    return value.isoformat() if value is not None else None


def build_tenant_backup(tenant):
    routers = list(Router.objects.filter(tenant=tenant).order_by("pk"))
    packages = list(Package.objects.filter(tenant=tenant).order_by("pk"))
    customers = list(Customer.objects.filter(tenant=tenant).order_by("pk"))
    payments = list(Payment.objects.filter(tenant=tenant).order_by("pk"))
    fields = list(TenantCustomerField.objects.filter(tenant=tenant).order_by("pk"))
    vouchers = list(TenantVoucher.objects.filter(tenant=tenant).order_by("pk"))

    return {
        "format": "bestbilling-tenant-backup",
        "schema_version": SCHEMA_VERSION,
        "tenant_id": str(tenant.pk),
        "created_at": _iso(timezone.now()),
        "packages": [
            {
                "id": item.pk,
                "name": item.name,
                "price": str(item.price),
                "speed": item.speed,
                "duration_seconds": int(item.duration.total_seconds()),
                "code": item.code,
                "is_active": item.is_active,
                "service_type": item.service_type,
                "mikrotik_profile": item.mikrotik_profile,
            }
            for item in packages
        ],
        "routers": [
            {
                "id": item.pk,
                "name": item.name,
                "description": item.description,
                "host": item.host,
                "api_port": item.api_port,
                "use_ssl": item.use_ssl,
                "username": item.username,
                "legacy_router_id": item.legacy_router_id,
                "is_enabled": item.is_enabled,
                "is_default": item.is_default,
            }
            for item in routers
        ],
        "customers": [
            {
                "id": item.pk,
                "name": item.name,
                "phone": item.phone,
                "username": item.username,
                "account_number": item.account_number,
                "package_id": item.package_id,
                "mac_address": item.mac_address,
                "ip_address": item.ip_address,
                "router_id": item.router_id,
                "mikrotik_router_id": item.mikrotik_router_id,
                "service_type": item.service_type,
                "pppoe_username": item.pppoe_username,
                "is_active": item.is_active,
                "expiry_date": _iso(item.expiry_date),
                "custom_fields": item.custom_fields,
                "messaging_consent": item.messaging_consent,
                "created_at": _iso(item.created_at),
                "updated_at": _iso(item.updated_at),
            }
            for item in customers
        ],
        "payments": [
            {
                "id": item.pk,
                "customer_id": item.customer_id,
                "amount": str(item.amount),
                "payment_method": item.payment_method,
                "payment_reference": item.payment_reference,
                "mpesa_code": item.mpesa_code,
                "package_id": item.package_id,
                "router_id": item.router_id,
                "mikrotik_router_id": item.mikrotik_router_id,
                "status": item.status,
                "router_sync_status": item.router_sync_status,
                "created_at": _iso(item.created_at),
                "completed_at": _iso(item.completed_at),
            }
            for item in payments
        ],
        "customer_fields": [
            {
                "id": item.pk,
                "label": item.label,
                "slug": item.slug,
                "field_type": item.field_type,
                "options": item.options,
                "is_required": item.is_required,
                "is_active": item.is_active,
                "position": item.position,
            }
            for item in fields
        ],
        "vouchers": [
            {
                "id": item.pk,
                "package_id": item.package_id,
                "router_id": item.router_id,
                "customer_id": item.customer_id,
                "batch_id": str(item.batch_id),
                "batch_name": item.batch_name,
                "code_hash": item.code_hash,
                "code_suffix": item.code_suffix,
                "status": item.status,
                "created_at": _iso(item.created_at),
                "expires_at": _iso(item.expires_at),
                "redeemed_at": _iso(item.redeemed_at),
                "router_sync_status": item.router_sync_status,
            }
            for item in vouchers
        ],
        "hotspot_portals": [
            {
                "id": item.pk,
                "router_id": item.router_id,
                "portal_title": item.portal_title,
                "description": item.description,
                "color_scheme": item.color_scheme,
                "card_shape": item.card_shape,
                "package_display_mode": item.package_display_mode,
            }
            for item in HotspotPortalSettings.objects.filter(
                router__tenant=tenant,
            ).order_by("pk")
        ],
        "mpesa_settings": _mpesa_settings_backup(tenant),
        "messaging_settings": _messaging_settings_backup(tenant),
        "notification_settings": _notification_settings_backup(tenant),
    }


def _mpesa_settings_backup(tenant):
    item = TenantMpesaSettings.objects.filter(tenant=tenant).first()
    if item is None:
        return None
    return {
        "id": item.pk,
        "environment": item.environment,
        "shortcode": item.shortcode,
    }


def _messaging_settings_backup(tenant):
    item = TenantMessagingSettings.objects.filter(tenant=tenant).first()
    if item is None:
        return None
    return {
        "id": item.pk,
        "sms_username": item.sms_username,
        "sms_sender_id": item.sms_sender_id,
        "whatsapp_phone_number_id": item.whatsapp_phone_number_id,
        "whatsapp_api_version": item.whatsapp_api_version,
    }


def _notification_settings_backup(tenant):
    item = TenantNotificationSettings.objects.filter(tenant=tenant).first()
    if item is None:
        return None
    return {
        "id": item.pk,
        "recipient_emails": item.recipient_emails,
        "payment_notifications": item.payment_notifications,
        "expiring_customer_notifications": item.expiring_customer_notifications,
        "router_failure_notifications": item.router_failure_notifications,
    }


def _require_dict_list(backup, key):
    value = backup.get(key)
    if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
        raise BackupRestoreError(f"Backup section '{key}' is invalid.")
    return value


def _record_id(item):
    value = item.get("id")
    if type(value) is not int or value < 1:
        raise BackupRestoreError("Backup contains an invalid record ID.")
    return value


def _text(item, key, *, max_length, allow_empty=False):
    value = item.get(key)
    if value is None and allow_empty:
        return ""
    if not isinstance(value, str) or len(value) > max_length:
        raise BackupRestoreError(f"Backup field '{key}' is invalid.")
    if not allow_empty and not value.strip():
        raise BackupRestoreError(f"Backup field '{key}' cannot be empty.")
    return value


def _bool(item, key, default=False):
    value = item.get(key, default)
    if type(value) is not bool:
        raise BackupRestoreError(f"Backup field '{key}' must be a boolean.")
    return value


def _integer(item, key, *, default=None, minimum=0, maximum=2 ** 31 - 1):
    value = item.get(key, default)
    if value is None and default is None:
        return None
    if type(value) is not int or value < minimum or value > maximum:
        raise BackupRestoreError(f"Backup field '{key}' is invalid.")
    return value


def _date(item, key, *, required=False):
    value = item.get(key)
    if value is None and not required:
        return None
    if not isinstance(value, str):
        raise BackupRestoreError(f"Backup field '{key}' is invalid.")
    parsed = parse_datetime(value)
    if parsed is None:
        raise BackupRestoreError(f"Backup field '{key}' is invalid.")
    return parsed


def _decimal(item, key):
    try:
        value = Decimal(str(item.get(key)))
    except (InvalidOperation, TypeError, ValueError):
        raise BackupRestoreError(f"Backup field '{key}' is invalid.") from None
    if not value.is_finite() or value < 0:
        raise BackupRestoreError(f"Backup field '{key}' is invalid.")
    return value


def _tenant_relation(model, pk, tenant, field="tenant"):
    if pk is None:
        return None
    try:
        return model.objects.get(pk=pk, **{field: tenant})
    except (model.DoesNotExist, ValueError, TypeError):
        raise BackupRestoreError("Backup contains a reference outside this ISP.") from None


def _ensure_no_cross_tenant_id(model, ids, tenant):
    for pk in ids:
        existing = model.objects.filter(pk=pk).first()
        if existing is not None and getattr(existing, "tenant_id", tenant.pk) != tenant.pk:
            raise BackupRestoreError("Backup record IDs conflict with another ISP.")


def restore_tenant_backup(tenant, backup):
    if not isinstance(backup, dict):
        raise BackupRestoreError("Backup must contain a JSON object.")
    if backup.get("format") != "bestbilling-tenant-backup":
        raise BackupRestoreError("This is not a BestBilling tenant backup.")
    if backup.get("schema_version") != SCHEMA_VERSION:
        raise BackupRestoreError("This backup version is not supported.")
    if backup.get("tenant_id") != str(tenant.pk):
        raise BackupRestoreError("This backup belongs to a different ISP.")

    keys = (
        "packages",
        "routers",
        "customers",
        "payments",
        "customer_fields",
        "vouchers",
        "hotspot_portals",
    )
    sections = {key: _require_dict_list(backup, key) for key in keys}
    if sum(len(items) for items in sections.values()) > MAX_RECORDS:
        raise BackupRestoreError(f"Backup exceeds the {MAX_RECORDS}-record restore limit.")
    for key in ("mpesa_settings", "messaging_settings", "notification_settings"):
        if backup.get(key) is not None and not isinstance(backup[key], dict):
            raise BackupRestoreError(f"Backup section '{key}' is invalid.")

    model_sections = (
        (Package, sections["packages"]),
        (Router, sections["routers"]),
        (Customer, sections["customers"]),
        (Payment, sections["payments"]),
        (TenantCustomerField, sections["customer_fields"]),
        (TenantVoucher, sections["vouchers"]),
    )
    for model, records in model_sections:
        _ensure_no_cross_tenant_id(
            model,
            [_record_id(record) for record in records],
            tenant,
        )

    created = {key: 0 for key in keys}
    try:
        with transaction.atomic():
            Tenant.objects.select_for_update().get(pk=tenant.pk)
            for item in sections["packages"]:
                pk = _record_id(item)
                if Package.objects.filter(pk=pk, tenant=tenant).exists():
                    continue
                service_type = _text(item, "service_type", max_length=10)
                if service_type not in ("hotspot", "pppoe"):
                    raise BackupRestoreError("Backup contains an unsupported service type.")
                duration = _integer(item, "duration_seconds", minimum=1, maximum=31536000)
                package = Package(
                    pk=pk,
                    tenant=tenant,
                    name=_text(item, "name", max_length=100),
                    price=_decimal(item, "price"),
                    speed=_text(item, "speed", max_length=50, allow_empty=True),
                    duration=timedelta(seconds=duration),
                    code=_text(item, "code", max_length=20, allow_empty=True),
                    is_active=_bool(item, "is_active"),
                    service_type=service_type,
                    mikrotik_profile=_text(item, "mikrotik_profile", max_length=50),
                )
                package.full_clean()
                package.save(force_insert=True)
                created["packages"] += 1

            for item in sections["routers"]:
                pk = _record_id(item)
                if Router.objects.filter(pk=pk, tenant=tenant).exists():
                    continue
                host = _text(item, "host", max_length=253)
                try:
                    validate_router_target(host)
                except ValidationError as exc:
                    raise BackupRestoreError(str(exc)) from None
                router = Router(
                    pk=pk,
                    tenant=tenant,
                    name=_text(item, "name", max_length=100),
                    description=_text(item, "description", max_length=255, allow_empty=True),
                    host=host,
                    api_port=_integer(item, "api_port", minimum=1, maximum=65535),
                    use_ssl=_bool(item, "use_ssl"),
                    username=_text(item, "username", max_length=64),
                    password_encrypted="",
                    is_enabled=False,
                    is_default=False,
                    legacy_router_id=_integer(item, "legacy_router_id"),
                )
                router.full_clean()
                router.save(force_insert=True)
                created["routers"] += 1

            for item in sections["customer_fields"]:
                pk = _record_id(item)
                if TenantCustomerField.objects.filter(pk=pk, tenant=tenant).exists():
                    continue
                field_type = _text(item, "field_type", max_length=10)
                if field_type not in dict(TenantCustomerField.FIELD_TYPE_CHOICES):
                    raise BackupRestoreError("Backup contains an unsupported customer field type.")
                options = item.get("options", [])
                if not isinstance(options, list) or len(options) > 50 or any(
                    not isinstance(option, str) or len(option) > 100 for option in options
                ):
                    raise BackupRestoreError("Backup contains invalid customer field options.")
                definition = TenantCustomerField(
                    pk=pk,
                    tenant=tenant,
                    label=_text(item, "label", max_length=80),
                    slug=_text(item, "slug", max_length=40),
                    field_type=field_type,
                    options=options,
                    is_required=_bool(item, "is_required"),
                    is_active=_bool(item, "is_active"),
                    position=_integer(item, "position", maximum=32767),
                )
                definition.full_clean()
                definition.save(force_insert=True)
                created["customer_fields"] += 1

            for item in sections["customers"]:
                pk = _record_id(item)
                if Customer.objects.filter(pk=pk, tenant=tenant).exists():
                    continue
                package = _tenant_relation(Package, item.get("package_id"), tenant)
                router = _tenant_relation(Router, item.get("mikrotik_router_id"), tenant)
                service_type = _text(item, "service_type", max_length=10)
                if service_type not in ("hotspot", "pppoe"):
                    raise BackupRestoreError("Backup contains an unsupported service type.")
                custom_fields = item.get("custom_fields", {})
                if not isinstance(custom_fields, dict) or len(custom_fields) > 50:
                    raise BackupRestoreError("Backup contains invalid customer custom fields.")
                for key, value in custom_fields.items():
                    if (
                        not isinstance(key, str)
                        or len(key) > 40
                        or not isinstance(value, (str, bool, int, float, type(None)))
                        or isinstance(value, float) and not math.isfinite(value)
                    ):
                        raise BackupRestoreError("Backup contains invalid customer custom fields.")
                customer = Customer(
                    pk=pk,
                    tenant=tenant,
                    name=_text(item, "name", max_length=100, allow_empty=True),
                    phone=_text(item, "phone", max_length=20),
                    username=_text(item, "username", max_length=50),
                    password=secrets.token_urlsafe(48),
                    credentials_reset_required=True,
                    messaging_consent=_bool(item, "messaging_consent"),
                    account_number=_text(item, "account_number", max_length=20, allow_empty=True) or None,
                    package=package,
                    mac_address=_text(item, "mac_address", max_length=17, allow_empty=True) or None,
                    ip_address=_text(item, "ip_address", max_length=39, allow_empty=True) or None,
                    router_id=_integer(item, "router_id", default=2),
                    mikrotik_router=router,
                    service_type=service_type,
                    pppoe_username=_text(item, "pppoe_username", max_length=50, allow_empty=True) or None,
                    pppoe_password="",
                    is_active=False,
                    expiry_date=_date(item, "expiry_date"),
                    custom_fields=custom_fields,
                )
                customer.full_clean()
                customer.save(force_insert=True)
                Customer.objects.filter(pk=customer.pk).update(
                    created_at=_date(item, "created_at", required=True),
                    updated_at=_date(item, "updated_at", required=True),
                )
                created["customers"] += 1

            for item in sections["payments"]:
                pk = _record_id(item)
                if Payment.objects.filter(pk=pk, tenant=tenant).exists():
                    continue
                customer = _tenant_relation(Customer, item.get("customer_id"), tenant)
                package = _tenant_relation(Package, item.get("package_id"), tenant)
                router = _tenant_relation(Router, item.get("mikrotik_router_id"), tenant)
                status = _text(item, "status", max_length=20)
                if status not in dict(Payment.PAYMENT_STATUS_CHOICES):
                    raise BackupRestoreError("Backup contains an unsupported payment status.")
                was_pending = status == "pending"
                if was_pending:
                    status = "failed"
                created_at = _date(item, "created_at", required=True)
                payment = Payment(
                    pk=pk,
                    tenant=tenant,
                    customer=customer,
                    amount=_decimal(item, "amount"),
                    payment_method=_text(item, "payment_method", max_length=20),
                    payment_reference=_text(item, "payment_reference", max_length=100, allow_empty=True),
                    mpesa_code=_text(item, "mpesa_code", max_length=50, allow_empty=True) or None,
                    package=package,
                    router_id=_integer(item, "router_id", default=2),
                    mikrotik_router=router,
                    status=status,
                    router_sync_status="not_required" if was_pending else _text(
                        item, "router_sync_status", max_length=20
                    ),
                    checkout_request_id=None,
                    created_at=created_at,
                    completed_at=_date(item, "completed_at"),
                )
                payment.full_clean()
                payment.save(force_insert=True)
                Payment.objects.filter(pk=payment.pk).update(
                    created_at=created_at,
                )
                created["payments"] += 1

            for item in sections["vouchers"]:
                pk = _record_id(item)
                if TenantVoucher.objects.filter(pk=pk, tenant=tenant).exists():
                    continue
                package = _tenant_relation(Package, item.get("package_id"), tenant)
                router = _tenant_relation(Router, item.get("router_id"), tenant)
                customer = _tenant_relation(Customer, item.get("customer_id"), tenant)
                code_hash = _text(item, "code_hash", max_length=64)
                if not re.fullmatch(r"[a-f0-9]{64}", code_hash):
                    raise BackupRestoreError("Backup contains an invalid voucher hash.")
                batch_id = item.get("batch_id")
                try:
                    batch_id = uuid.UUID(str(batch_id))
                except (ValueError, TypeError, AttributeError):
                    raise BackupRestoreError("Backup contains an invalid voucher batch ID.") from None
                status = _text(item, "status", max_length=10)
                if status not in dict(TenantVoucher.STATUS_CHOICES):
                    raise BackupRestoreError("Backup contains an unsupported voucher status.")
                voucher = TenantVoucher(
                    pk=pk,
                    tenant=tenant,
                    package=package,
                    router=router,
                    customer=customer,
                    batch_id=batch_id,
                    batch_name=_text(item, "batch_name", max_length=100, allow_empty=True),
                    code_hash=code_hash,
                    code_suffix=_text(item, "code_suffix", max_length=4),
                    status=status,
                    expires_at=_date(item, "expires_at", required=True),
                    redeemed_at=_date(item, "redeemed_at"),
                    router_sync_status=_text(item, "router_sync_status", max_length=20),
                )
                voucher.full_clean()
                voucher.save(force_insert=True)
                TenantVoucher.objects.filter(pk=voucher.pk).update(
                    created_at=_date(item, "created_at", required=True),
                )
                created["vouchers"] += 1

            for item in sections["hotspot_portals"]:
                router = _tenant_relation(Router, item.get("router_id"), tenant)
                pk = _record_id(item)
                if HotspotPortalSettings.objects.filter(router=router).exists():
                    continue
                portal = HotspotPortalSettings(
                    pk=pk,
                    router=router,
                    portal_title=_text(item, "portal_title", max_length=100),
                    description=_text(item, "description", max_length=200, allow_empty=True),
                    color_scheme=_text(item, "color_scheme", max_length=16),
                    card_shape=_text(item, "card_shape", max_length=16),
                    package_display_mode=_text(item, "package_display_mode", max_length=16),
                )
                portal.full_clean()
                portal.save(force_insert=True)
                created["hotspot_portals"] += 1

            _restore_singleton_settings(tenant, backup, created)
    except (IntegrityError, ValidationError, ValueError, TypeError) as exc:
        raise BackupRestoreError(
            "Restore was not applied because a record is invalid or conflicts with existing tenant data."
        ) from exc

    return created


def _restore_singleton_settings(tenant, backup, created):
    item = backup.get("mpesa_settings")
    if item and not TenantMpesaSettings.objects.filter(tenant=tenant).exists():
        environment = _text(item, "environment", max_length=12)
        if environment not in dict(TenantMpesaSettings.ENVIRONMENT_CHOICES):
            raise BackupRestoreError("Backup contains an unsupported M-Pesa environment.")
        instance = TenantMpesaSettings(
            pk=_record_id(item),
            tenant=tenant,
            is_enabled=False,
            environment=environment,
            shortcode=_text(item, "shortcode", max_length=20),
            consumer_key_encrypted="",
            consumer_secret_encrypted="",
            passkey_encrypted="",
        )
        instance.full_clean()
        instance.save(force_insert=True)
        created["mpesa_settings"] = 1

    item = backup.get("messaging_settings")
    if item and not TenantMessagingSettings.objects.filter(tenant=tenant).exists():
        instance = TenantMessagingSettings(
            pk=_record_id(item),
            tenant=tenant,
            sms_username=_text(item, "sms_username", max_length=100, allow_empty=True),
            sms_sender_id=_text(item, "sms_sender_id", max_length=16, allow_empty=True),
            whatsapp_phone_number_id=_text(item, "whatsapp_phone_number_id", max_length=100, allow_empty=True),
            whatsapp_api_version=_text(item, "whatsapp_api_version", max_length=8),
            sms_api_key_encrypted="",
            whatsapp_access_token_encrypted="",
        )
        instance.full_clean()
        instance.save(force_insert=True)
        created["messaging_settings"] = 1

    item = backup.get("notification_settings")
    if item and not TenantNotificationSettings.objects.filter(tenant=tenant).exists():
        instance = TenantNotificationSettings(
            pk=_record_id(item),
            tenant=tenant,
            recipient_emails=_text(item, "recipient_emails", max_length=10000, allow_empty=True),
            payment_notifications=_bool(item, "payment_notifications"),
            expiring_customer_notifications=_bool(item, "expiring_customer_notifications"),
            router_failure_notifications=_bool(item, "router_failure_notifications"),
        )
        instance.full_clean()
        instance.save(force_insert=True)
        created["notification_settings"] = 1
