import json
import logging
import random
import secrets
import string
from datetime import datetime

from django.conf import settings
from django.db import transaction
from django.http import HttpResponse, HttpResponseRedirect, JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from .mikrotik_pppoe import ROUTER_HOST, ROUTER_PASS, ROUTER_PORT, ROUTER_USER
from .mikrotik_status_checker import MikroTikAPI
from tenants.models import TenantPayment

from . import platform_services
from .models import Customer, Package, Payment, TenantMpesaSettings
from .mpesa import stk_push
from .integration_services import IntegrationError, daraja_stk_push
from .services import (
    activate_customer,
    deactivate_customer_on_router,
    sync_customer_to_router,
)
from .audit_services import record_audit_event
from .notification_services import send_tenant_notification

logger = logging.getLogger(__name__)


# ===== HELPERS =====

def normalize_phone(phone):
    phone = str(phone).strip()
    if phone.startswith("+"):
        phone = phone.replace("+", "")
    if phone.startswith("254"):
        return phone
    if phone.startswith("0"):
        return "254" + phone[1:]
    return phone


def generate_account():
    return "".join(random.choices(string.ascii_uppercase + string.digits, k=8))


def _active_payment_tenant(request):
    """Return the active tenant resolved from the verified request host."""
    tenant = getattr(request, "tenant", None)
    if tenant is None or tenant.status != "active":
        return None
    return tenant





def home(request):
    return HttpResponse("ISP Billing System is Running 🚀")


# ===== M-PESA CALLBACK =====

@csrf_exempt
@require_http_methods(["POST"])
def mpesa_callback(request):
    # Safaricom uses one shared callback URL; resolve ownership from Payment,
    # never from the callback request hostname.
    ack = JsonResponse({"ResultCode": 0, "ResultDesc": "Accepted"})

    try:
        data = json.loads(request.body.decode("utf-8"))
        result = data.get("Body", {}).get("stkCallback", {})
        result_code = result.get("ResultCode")
        checkout_id = result.get("CheckoutRequestID")

        if not checkout_id:
            logger.warning("M-Pesa callback missing CheckoutRequestID")
            return ack

        items = result.get("CallbackMetadata", {}).get("Item", [])
        receipt = next(
            (
                item.get("Value")
                for item in items
                if item.get("Name") == "MpesaReceiptNumber"
            ),
            None,
        )

        saas_matches = list(
            TenantPayment.objects.select_related("subscription", "tenant")
            .filter(provider="mpesa", checkout_request_id=checkout_id)[:2]
        )
        if saas_matches:
            if len(saas_matches) != 1 or Payment.objects.filter(
                checkout_request_id=checkout_id
            ).exists():
                logger.warning("Ambiguous SaaS M-Pesa callback: checkout_id=%s", checkout_id)
                return ack
            if result_code == 0 and not receipt:
                logger.error("Successful SaaS callback missing receipt: checkout_id=%s", checkout_id)
                return ack
            platform_services.complete_saas_payment(
                saas_matches[0].pk,
                result_code,
                receipt,
            )
            return ack

        payment_id = None
        customer = None

        # Resolve all records for this checkout ID before checking status.
        # Any duplicate ID is ambiguous, regardless of payment status.
        with transaction.atomic():
            matches = list(
                Payment.objects.select_for_update()
                .select_related("tenant", "customer", "package")
                .filter(checkout_request_id=checkout_id)[:2]
            )

            if len(matches) != 1:
                logger.warning(
                    "Duplicate or unknown callback: checkout_id=%s",
                    checkout_id,
                )
                return ack

            payment = matches[0]

            if payment.status != "pending":
                logger.info(
                    "Ignoring callback for non-pending payment %s: status=%s",
                    payment.pk,
                    payment.status,
                )
                return ack

            if (
                not payment.tenant_id
                or payment.customer_id is None
                or payment.tenant_id != payment.customer.tenant_id
            ):
                logger.error(
                    "Payment %s rejected: payment/customer tenant mismatch",
                    payment.pk,
                )
                return ack

            # Failed callbacks never activate subscribers.
            if result_code != 0:
                payment.status = "failed"
                payment.router_sync_status = "not_required"
                payment.save(update_fields=["status", "router_sync_status"])
                logger.warning(
                    "M-Pesa payment failed for checkout_id=%s",
                    checkout_id,
                )
                return ack

            # A successful result without a receipt is not sufficient proof
            # of payment and must not activate the subscriber.
            if not receipt:
                logger.error(
                    "Successful callback missing receipt: checkout_id=%s",
                    checkout_id,
                )
                return ack

            package = payment.package
            if (
                package is None
                or package.tenant_id != payment.tenant_id
                or package.tenant_id != payment.customer.tenant_id
            ):
                logger.error(
                    "Payment %s rejected: package/customer/payment tenant mismatch",
                    payment.pk,
                )
                return ack

            payment.status = "completed"
            payment.mpesa_code = str(receipt)
            payment.completed_at = timezone.now()
            payment.save(
                update_fields=["status", "mpesa_code", "completed_at"]
            )

            customer = activate_customer(payment.customer, package)
            payment_id = payment.pk
            record_audit_event(
                tenant=payment.tenant,
                action="payment.mpesa.completed",
                object_type="Payment",
                object_id=payment.pk,
                summary=f"Safaricom confirmed payment for subscriber '{payment.customer.username}'.",
            )

        # Router synchronization is intentionally outside the DB transaction.
        try:
            synced = sync_customer_to_router(customer)
        except Exception:
            logger.exception(
                "Router synchronization raised an exception for payment %s",
                payment_id,
            )
            synced = False

        Payment.objects.filter(
            pk=payment_id,
            status="completed",
        ).update(
            router_sync_status="succeeded" if synced else "failed"
        )
        send_tenant_notification(
            tenant=payment.tenant,
            event_type="payment",
            dedupe_key=f"payment:{payment_id}:completed",
            subject="ISP subscription payment completed",
            body=(
                f"Payment {payment_id} for subscriber {customer.username} "
                f"was completed. Router synchronization "
                f"{'succeeded' if synced else 'failed'}."
            ),
        )

        if synced:
            logger.info("Router synchronization succeeded for payment %s", payment_id)
        else:
            logger.error(
                "Router synchronization failed for payment %s; retry required",
                payment_id,
            )

    except Exception:
        logger.exception("M-Pesa callback processing error")

    return ack

# ===== GRANT: initiate payment =====

@csrf_exempt
@require_http_methods(["POST"])
def grant(request):
    tenant = _active_payment_tenant(request)
    if tenant is None:
        return JsonResponse(
            {"status": "error", "message": "ISP site unavailable"},
            status=404,
        )

    try:
        data = json.loads(request.body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse(
            {"status": "error", "message": "Invalid JSON"},
            status=400,
        )

    try:
        phone = data.get("phone_number")
        plan_id = data.get("plan_id")
        router_id = data.get("router_id", 2)
        account_number = data.get("account_number")

        if not phone or not plan_id:
            return JsonResponse(
                {"status": "error", "message": "Missing required fields"},
                status=400,
            )

        phone = normalize_phone(phone)

        # Resolve the package only inside the tenant identified by the host.
        package_query = Package.objects.filter(
            tenant=tenant,
            is_active=True,
        )
        package = None
        if str(plan_id).isdigit():
            package = package_query.filter(id=int(plan_id)).first()
        if package is None:
            package = package_query.filter(code=str(plan_id)).first()

        if package is None:
            return JsonResponse(
                {"status": "error", "message": "Invalid plan"},
                status=400,
            )

        mpesa_settings = TenantMpesaSettings.objects.filter(
            tenant=tenant,
        ).first()
        if mpesa_settings is not None and not mpesa_settings.is_enabled:
            return JsonResponse(
                {"status": "error", "message": "M-Pesa is disabled for this ISP."},
                status=503,
            )
        if mpesa_settings is None and not settings.MPESA_ALLOW_SHARED_CREDENTIALS:
            return JsonResponse(
                {
                    "status": "error",
                    "message": "M-Pesa has not been configured for this ISP.",
                },
                status=503,
            )

        account_number = str(account_number or "").strip().upper()
        customer = None

        if account_number:
            # Existing account in this tenant: renewals and returning phones.
            # The paying phone may differ from the registered phone.
            customer = Customer.objects.filter(
                tenant=tenant,
                service_type=package.service_type,
                account_number=account_number,
            ).first()

            # Unknown account: hotspot falls through to find/create by phone
            # (new captive-portal phones send a random cookie account).
            if customer is None and package.service_type != "hotspot":
                return JsonResponse(
                    {
                        "status": "error",
                        "message": "Account not found. Check your account number and service type.",
                    },
                    status=404,
                )

        if customer is not None:
            pass  # matched by account number

        elif package.service_type == "pppoe":
            # Preserve legacy PPPoE phone-based login.
            customer = Customer.objects.filter(
                tenant=tenant,
                service_type="pppoe",
                phone=phone,
            ).first()

            if customer is None:
                return JsonResponse(
                    {
                        "status": "error",
                        "message": "PPPoE account not found. Contact support.",
                    },
                    status=404,
                )

        elif package.service_type == "hotspot":
            # Preserve legacy Hotspot reuse/creation when no account is supplied.
            customer = Customer.objects.filter(
                tenant=tenant,
                phone=phone,
                service_type="hotspot",
            ).first()

            if customer is None:
                username = generate_account()
                while (
                    Customer.objects.filter(
                        tenant=tenant,
                        account_number=username,
                    ).exists()
                    or Customer.objects.filter(
                        tenant=tenant,
                        username=username,
                    ).exists()
                ):
                    username = generate_account()

                customer = Customer.objects.create(
                    tenant=tenant,
                    phone=phone,
                    username=username,
                    password=secrets.token_urlsafe(12),
                    account_number=username,
                    router_id=router_id,
                    service_type="hotspot",
                )
                logger.info(
                    "NEW HOTSPOT CUSTOMER CREATED for tenant %s: %s",
                    tenant.slug,
                    username,
                )

        else:
            return JsonResponse(
                {"status": "error", "message": "Invalid service type"},
                status=400,
            )

        # Final relationship check before initiating any external payment.
        if customer.tenant_id != tenant.pk or package.tenant_id != tenant.pk:
            logger.error("Checkout rejected due to tenant relationship mismatch")
            return JsonResponse(
                {"status": "error", "message": "Invalid subscriber or package"},
                status=400,
            )

        # Preserve the existing Daraja call and its argument order.
        # The existing STK-before-payment-row ordering is retained here.
        try:
            if mpesa_settings is None:
                stk_response = stk_push(phone, package.price, customer.account_number)
            else:
                stk_response = daraja_stk_push(
                    mpesa_settings,
                    phone,
                    package.price,
                    customer.account_number,
                )
        except IntegrationError as exc:
            return JsonResponse(
                {"status": "error", "message": exc.message},
                status=503,
            )
        logger.info("STK push initiated for tenant %s", tenant.slug)

        checkout_id = (
            stk_response.get("CheckoutRequestID")
            if isinstance(stk_response, dict)
            else None
        )
        if not checkout_id:
            logger.error("STK push returned no CheckoutRequestID for tenant %s", tenant.slug)
            return JsonResponse(
                {"status": "error", "message": "STK Push failed"},
                status=500,
            )

        Payment.objects.create(
            tenant=tenant,
            customer=customer,
            amount=package.price,
            package=package,
            router_id=customer.router_id,
            status="pending",
            router_sync_status="pending",
            checkout_request_id=checkout_id,
        )

        return JsonResponse({
            "status": "success",
            "message": "Payment processing initiated",
            "checkout_request_id": checkout_id,
            "account_number": customer.account_number,
            "service_type": package.service_type,
        })

    except Exception:
        logger.exception("GRANT ERROR")
        return JsonResponse(
            {"status": "error", "message": "Server error"},
            status=500,
        )

# ===== VERIFY: poll payment status (read-only) =====
# Activation happens ONLY in the callback. The old verify also activated, which
# would double-extend PPPoE time now that renewals stack.
# Public verification confirms payment only; it must never disclose subscriber
# credentials to a payer who may not own the account.

@csrf_exempt
@require_http_methods(["POST"])
def verify(request):
    tenant = _active_payment_tenant(request)
    if tenant is None:
        return JsonResponse(
            {"Status": "danger", "Message": "ISP site unavailable"},
            status=404,
        )

    try:
        data = json.loads(request.body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse(
            {"Status": "danger", "Message": "Invalid JSON"},
            status=400,
        )

    try:
        account_number = data.get("account_number")
        checkout_id = data.get("checkout_request_id")

        if not account_number or not checkout_id:
            return JsonResponse(
                {
                    "Status": "danger",
                    "Message": "Account number and checkout ID are required",
                },
                status=400,
            )

        customer = Customer.objects.filter(
            tenant=tenant,
            account_number=account_number,
        ).first()

        if customer is None:
            return JsonResponse(
                {"Status": "danger", "Message": "Account not found"},
                status=404,
            )

        payment = Payment.objects.filter(
            tenant=tenant,
            customer=customer,
            checkout_request_id=checkout_id,
        ).first()

        if payment is None:
            return JsonResponse(
                {"Status": "danger", "Message": "Payment not found"},
                status=404,
            )

        if payment.status == "completed":
            if (
                payment.tenant_id != customer.tenant_id
                or payment.package_id is None
                or payment.package.tenant_id != tenant.pk
            ):
                logger.error(
                    "Verification rejected for inconsistent payment %s",
                    payment.pk,
                )
                return JsonResponse(
                    {"Status": "danger", "Message": "Payment record invalid"},
                    status=400,
                )

            return JsonResponse({
                "Status": "success",
                "Message": (
                    "Payment completed. Sign in with your existing account "
                    "credentials, or contact your ISP for help."
                ),
            })

        if payment.status == "failed":
            return JsonResponse({
                "Status": "danger",
                "Message": "Payment was not successful. Please try again.",
            })

        return JsonResponse({
            "Status": "pending",
            "Message": "Payment verification in progress",
        })

    except Exception:
        logger.exception("VERIFY ERROR")
        return JsonResponse(
            {"Status": "danger", "Message": "Server error"},
            status=500,
        )

# ===== DEACTIVATE EXPIRED (hotspot + PPPoE) =====
# Protected endpoint: POST requests must include the X-Cron-Secret header.

@csrf_exempt
@require_http_methods(["POST"])
def deactivate_expired(request):
    secret = getattr(settings, "CRON_SECRET", None)
    if not secret or request.headers.get("X-Cron-Secret") != secret:
        return JsonResponse({"status": "error", "message": "Forbidden"}, status=403)

    try:
        expired = Customer.objects.filter(is_active=True, expiry_date__lt=timezone.now())

        count = 0
        for customer in expired:
            # Flip is_active only after the router confirms; otherwise retry next run.
            if deactivate_customer_on_router(customer):
                customer.is_active = False
                customer.save(update_fields=["is_active", "updated_at"])
                count += 1
            else:
                logger.error("Could not disable %s on router; will retry", customer.username)

        return JsonResponse({"status": "success", "deactivated": count})

    except Exception:
        logger.exception("Deactivation error")
        return JsonResponse({"status": "error", "message": "Server error"}, status=500)


# ===== HOTSPOT VIEWS =====

@csrf_exempt
@require_http_methods(["GET"])
def hotspot_login(request):
    try:
        context = {
            "dst": request.GET.get("dst", ""),
            "link_login": request.GET.get("link-login", ""),
            "link_orig": request.GET.get("link-orig", ""),
            "username": request.GET.get("username", ""),
        }
        return render(request, "hotspot_login.html", context)
    except Exception as e:
        logger.error(f"Hotspot login error: {e}")
        return HttpResponse("Error loading login page")


@csrf_exempt
@require_http_methods(["GET", "POST"])
def authenticate_user(request):
    try:
        tenant = _active_payment_tenant(request)
        if tenant is None:
            return HttpResponse("DENY", status=404)
        username = (
            request.GET.get("username")
            or request.POST.get("username")
            or request.GET.get("user")
        )
        link_login = request.GET.get("link-login") or request.POST.get("link_login")

        if not username:
            return HttpResponse("DENY")

        customer = Customer.objects.filter(
            tenant=tenant,
            username=username,
        ).first()
        if not customer:
            return HttpResponse("DENY")
        if not customer.is_active:
            return HttpResponse("DENY")
        if customer.is_expired():
            customer.is_active = False
            customer.save()
            deactivate_customer_on_router(customer)
            return HttpResponse("DENY")

        if link_login:
            return HttpResponseRedirect(link_login)

        return HttpResponse("ALLOW")

    except Exception as e:
        logger.error(f"Authentication error: {e}")
        return HttpResponse("DENY")


def auto_login(request):
    tenant = _active_payment_tenant(request)
    if tenant is None:
        return HttpResponse("DENY", status=404)
    username = request.GET.get("username")
    customer = Customer.objects.filter(
        tenant=tenant,
        username=username,
        is_active=True,
    ).first()
    if customer:
        return HttpResponse("ALLOW")
    return HttpResponse("DENY")


# ===== MPESA CODE REDEMPTION =====
# Confirms a completed payment and restores router provisioning without exposing
# credentials to whoever holds the receipt code.

@csrf_exempt
@require_http_methods(["POST"])
def redeem_mpesa_code(request):
    tenant = _active_payment_tenant(request)
    if tenant is None:
        return JsonResponse(
            {"status": "error", "message": "ISP site unavailable"},
            status=404,
        )

    try:
        data = json.loads(request.body.decode("utf-8"))
        mpesa_code = (data.get("mpesa_code") or "").strip().upper()

        if not mpesa_code:
            return JsonResponse(
                {"status": "error", "message": "M-Pesa code required"},
                status=400,
            )

        payment = (
            Payment.objects.select_related("customer", "package")
            .filter(tenant=tenant, mpesa_code=mpesa_code)
            .first()
        )

        if payment is None:
            return JsonResponse(
                {"status": "error", "message": "Invalid or unknown M-Pesa code"},
                status=404,
            )

        if payment.status != "completed":
            return JsonResponse(
                {"status": "error", "message": "Payment not completed"},
                status=400,
            )

        customer = payment.customer
        package = payment.package

        if (
            payment.tenant_id != tenant.pk
            or customer.tenant_id != tenant.pk
            or package is None
            or package.tenant_id != tenant.pk
            or customer.package_id != package.pk
        ):
            logger.error(
                "Receipt redemption rejected for inconsistent payment %s",
                payment.pk,
            )
            return JsonResponse(
                {"status": "error", "message": "Payment record invalid"},
                status=400,
            )

        if not customer.is_active or customer.is_expired():
            return JsonResponse(
                {"status": "error", "message": "This code's package has expired"},
                status=400,
            )

        # This endpoint restores credentials only; it never extends expiry.
        if not sync_customer_to_router(customer):
            return JsonResponse(
                {"status": "error", "message": "Could not reach the router, try again"},
                status=502,
            )

        return JsonResponse({
            "status": "success",
            "message": (
                "Payment confirmed. Sign in with your existing account "
                "credentials, or contact your ISP for help."
            ),
        })

    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse(
            {"status": "error", "message": "Invalid JSON"},
            status=400,
        )
    except Exception:
        logger.exception("M-Pesa redemption error")
        return JsonResponse(
            {"status": "error", "message": "Server error"},
            status=500,
        )

# ===== MIKROTIK STATUS =====

@require_http_methods(["GET"])
def mikrotik_dashboard(request):
    """HTML dashboard for MikroTik status"""
    html = '''
    <!DOCTYPE html>
    <html>
    <head>
        <title>MikroTik Status Dashboard</title>
        <script src="https://cdn.tailwindcss.com"></script>
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
    </head>
    <body class="bg-gray-100">
        <div class="container mx-auto p-4">
            <h1 class="text-4xl font-bold mb-6 text-center">MikroTik Status Dashboard</h1>
            <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
                <div class="bg-white shadow rounded-lg p-6">
                    <h2 class="text-2xl font-bold mb-4">System Identity</h2>
                    <div id="identity" class="text-gray-700">Loading...</div>
                </div>
                <div class="bg-white shadow rounded-lg p-6">
                    <h2 class="text-2xl font-bold mb-4">Interfaces</h2>
                    <div id="interfaces" class="text-gray-700">Loading...</div>
                </div>
                <div class="bg-white shadow rounded-lg p-6">
                    <h2 class="text-2xl font-bold mb-4">IP Addresses</h2>
                    <div id="ip_addresses" class="text-gray-700">Loading...</div>
                </div>
                <div class="bg-white shadow rounded-lg p-6">
                    <h2 class="text-2xl font-bold mb-4">Active Hotspot Users</h2>
                    <div id="hotspot_active" class="text-gray-700">Loading...</div>
                </div>
            </div>
            <button onclick="refreshStatus()" class="mt-6 w-full bg-blue-500 text-white py-2 rounded hover:bg-blue-600">
                Refresh Status
            </button>
        </div>
        <script>
            async function loadStatus() {
                try {
                    const response = await fetch('/api/mikrotik-status/');
                    const json = await response.json();
                    if (json.status === 'success') {
                        document.getElementById('identity').innerHTML = '<pre>' + JSON.stringify(json.data.identity, null, 2) + '</pre>';
                        document.getElementById('interfaces').innerHTML = '<pre>' + JSON.stringify(json.data.interfaces, null, 2) + '</pre>';
                        document.getElementById('ip_addresses').innerHTML = '<pre>' + JSON.stringify(json.data.ip_addresses, null, 2) + '</pre>';
                        document.getElementById('hotspot_active').innerHTML = '<pre>Active Users: ' + json.data.hotspot_active.length + '</pre>';
                    } else {
                        document.getElementById('identity').innerHTML = '<p class="text-red-500">Error: ' + json.message + '</p>';
                    }
                } catch (error) {
                    document.getElementById('identity').innerHTML = '<p class="text-red-500">Failed to load status</p>';
                }
            }
            function refreshStatus() {
                ['identity','interfaces','ip_addresses','hotspot_active'].forEach(id => {
                    document.getElementById(id).innerHTML = 'Loading...';
                });
                loadStatus();
            }
            loadStatus();
            setInterval(loadStatus, 30000);
        </script>
    </body>
    </html>
    '''
    return HttpResponse(html)


@require_http_methods(["GET"])
def mikrotik_status(request):
    # Credentials now come from environment variables (see mikrotik_pppoe.py).
    try:
        api = MikroTikAPI(ROUTER_HOST, ROUTER_USER, ROUTER_PASS, ROUTER_PORT)

        if not api.connect():
            return JsonResponse(
                {"status": "error", "message": "Failed to connect to MikroTik"}, status=500
            )

        if not api.send_command("/login", {"name": ROUTER_USER, "password": ROUTER_PASS}):
            api.disconnect()
            return JsonResponse(
                {"status": "error", "message": "Authentication failed"}, status=401
            )

        data = {
            "identity": api.get_system_identity(),
            "interfaces": api.get_interface_status(),
            "ip_addresses": api.get_ip_address(),
            "hotspot_users": api.get_hotspot_users(),
            "hotspot_active": api.get_hotspot_active(),
            "timestamp": datetime.now().isoformat(),
        }
        api.disconnect()

        return JsonResponse({"status": "success", "data": data})

    except Exception:
        logger.exception("MikroTik status error")
        return JsonResponse({"status": "error", "message": "Server error"}, status=500)

def pppoe_purchase(request):
    tenant = _active_payment_tenant(request)
    if tenant is None:
        return HttpResponse("ISP site unavailable.", status=404)

    packages = Package.objects.filter(
        tenant=tenant,
        is_active=True,
    ).order_by("service_type", "price", "name")

    return render(request, "pppoe_purchase.html", {
        "tenant": tenant,
        "packages": packages,
    })

@csrf_exempt
@require_http_methods(["POST"])
def account_lookup(request):
    tenant = _active_payment_tenant(request)

    if tenant is None:
        return JsonResponse(
            {"status": "error", "message": "ISP site unavailable"},
            status=404,
        )

    try:
        data = json.loads(request.body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse(
            {"status": "error", "message": "Invalid request"},
            status=400,
        )

    account_number = str(data.get("account_number") or "").strip().upper()
    service_type = str(data.get("service_type") or "").strip().lower()

    if not account_number or service_type not in ("hotspot", "pppoe"):
        return JsonResponse(
            {"status": "error", "message": "Enter a valid account number and service type"},
            status=400,
        )

    customer = Customer.objects.filter(
        tenant=tenant,
        account_number=account_number,
        service_type=service_type,
    ).only("name").first()

    if customer is None:
        return JsonResponse(
            {"status": "error", "message": "Account not found. Check your details."},
            status=404,
        )

    return JsonResponse({
        "status": "success",
        "customer_name": customer.name,
    })
