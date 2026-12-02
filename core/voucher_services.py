import hashlib
import secrets
import string
import uuid
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from .models import Customer, Package, Router, TenantVoucher
from .router_ops import resolve_router
from .services import activate_customer, sync_customer_to_router

CODE_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
CODE_LENGTH = 16


class VoucherError(Exception):
    def __init__(self, message, status_code=400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def normalize_voucher_code(value):
    if not isinstance(value, str):
        return ""
    compact = value.strip().upper().replace("-", "").replace(" ", "")
    if len(compact) != CODE_LENGTH or any(char not in CODE_ALPHABET for char in compact):
        return ""
    return compact


def voucher_code_hash(code):
    return hashlib.sha256(code.encode("ascii")).hexdigest()


def _new_code():
    raw = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
    return "-".join(raw[index:index + 4] for index in range(0, CODE_LENGTH, 4))


@transaction.atomic
def issue_voucher_batch(
    *,
    tenant,
    package,
    router,
    batch_name,
    quantity,
    expiry_days,
    created_by,
):
    if package.tenant_id != tenant.pk or not package.is_active or package.service_type != "hotspot":
        raise VoucherError("Choose an active hotspot package belonging to this ISP.")
    if router.tenant_id != tenant.pk or not router.is_enabled:
        raise VoucherError("Choose an enabled router belonging to this ISP.")

    batch_id = uuid.uuid4()
    expires_at = timezone.now() + timedelta(days=expiry_days)
    vouchers = []
    issued_codes = []
    digests = set()

    for _ in range(quantity):
        code = _new_code()
        digest = voucher_code_hash(normalize_voucher_code(code))
        while digest in digests or TenantVoucher.objects.filter(
            tenant=tenant,
            code_hash=digest,
        ).exists():
            code = _new_code()
            digest = voucher_code_hash(normalize_voucher_code(code))
        digests.add(digest)
        issued_codes.append(code)
        vouchers.append(TenantVoucher(
            tenant=tenant,
            package=package,
            router=router,
            batch_id=batch_id,
            batch_name=batch_name.strip(),
            code_hash=digest,
            code_suffix=code[-4:],
            created_by=created_by,
            expires_at=expires_at,
        ))

    TenantVoucher.objects.bulk_create(vouchers)
    return batch_id, issued_codes, expires_at


def _new_customer_credentials(tenant):
    username = "".join(
        secrets.choice(string.ascii_uppercase + string.digits)
        for _ in range(10)
    )
    while Customer.objects.filter(
        tenant=tenant,
        username=username,
    ).exists() or Customer.objects.filter(
        tenant=tenant,
        account_number=username,
    ).exists():
        username = "".join(
            secrets.choice(string.ascii_uppercase + string.digits)
            for _ in range(10)
        )
    password = secrets.token_urlsafe(12)
    return username, password


def redeem_voucher(code, tenant, customer=None, allow_replay=True):
    normalized_code = normalize_voucher_code(code)
    if not normalized_code:
        raise VoucherError("Enter a valid voucher code.", 400)

    with transaction.atomic():
        voucher = (
            TenantVoucher.objects.select_for_update(of=("self",))
            .select_related("package", "router", "customer")
            .filter(
                tenant=tenant,
                code_hash=voucher_code_hash(normalized_code),
            )
            .first()
        )
        if voucher is None:
            raise VoucherError("Voucher code was not found for this ISP.", 404)

        now = timezone.now()
        if voucher.status == "unused" and voucher.expires_at <= now:
            raise VoucherError("This voucher has expired.", 400)
        if voucher.status in ("expired", "revoked"):
            raise VoucherError("This voucher is no longer valid.", 400)

        if (
            voucher.package.tenant_id != tenant.pk
            or voucher.router.tenant_id != tenant.pk
            or not voucher.router.is_enabled
            or voucher.package.service_type != "hotspot"
        ):
            raise VoucherError("The voucher's service configuration is unavailable.", 409)

        replay = voucher.status == "redeemed"
        if replay:
            if not allow_replay:
                raise VoucherError("This voucher has already been redeemed.", 409)
            if voucher.customer_id is None:
                raise VoucherError("This voucher has already been used.", 409)
            target_customer = voucher.customer
            if customer is not None and target_customer.pk != customer.pk:
                raise VoucherError("This voucher was already assigned to another subscriber.", 409)
            if (
                target_customer.tenant_id != tenant.pk
                or not target_customer.is_active
                or target_customer.is_expired()
            ):
                raise VoucherError("The subscriber's voucher service has expired.", 409)
        else:
            if customer is not None:
                if customer.tenant_id != tenant.pk or customer.service_type != "hotspot":
                    raise VoucherError("Choose a hotspot subscriber belonging to this ISP.", 400)
                customer_router = resolve_router(customer)
                if customer_router is None or customer_router.pk != voucher.router_id:
                    raise VoucherError(
                        "The voucher and subscriber must use the same enabled router.",
                        400,
                    )
                target_customer = customer
            else:
                username, password = _new_customer_credentials(tenant)
                target_customer = Customer(
                    tenant=tenant,
                    phone="voucher",
                    username=username,
                    password=password,
                    account_number=username,
                    service_type="hotspot",
                    mikrotik_router=voucher.router,
                    router_id=voucher.router.legacy_router_id or 2,
                )
                target_customer.save()

            activate_customer(target_customer, voucher.package)
            voucher.customer = target_customer
            voucher.status = "redeemed"
            voucher.redeemed_at = now
            voucher.router_sync_status = "pending"
            voucher.save(update_fields=[
                "customer",
                "status",
                "redeemed_at",
                "router_sync_status",
            ])

    synced = bool(sync_customer_to_router(target_customer))
    voucher.router_sync_status = "succeeded" if synced else "failed"
    voucher.save(update_fields=["router_sync_status"])
    return target_customer, synced, replay
