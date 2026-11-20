import json
import logging
import random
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
from .models import Customer, Package, Payment
from .mpesa import stk_push
from .tenant_utils import default_tenant
from .services import (
    activate_customer,
    deactivate_customer_on_router,
    sync_customer_to_router,
)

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


def _credentials(customer):
    """(username, password) the customer must use, depending on service type."""
    if customer.service_type == "pppoe":
        return customer.pppoe_username, customer.pppoe_password
    return customer.username, customer.password


def home(request):
    return HttpResponse("ISP Billing System is Running 🚀")

def pppoe_purchase(request):
    customer = Customer.objects.filter(
        account_number="BWM5CJBA",
        service_type="pppoe"
    ).first()

    if not customer:
        return HttpResponse("PPPoE account not found.", status=404)

    package = Package.objects.filter(
        id=7,
        service_type="pppoe",
        is_active=True
    ).first()

    if not package:
        return HttpResponse("PPPoE package unavailable.", status=404)

    return render(request, "pppoe_purchase.html", {
        "customer": customer,
        "package": package,
    })

# ===== M-PESA CALLBACK =====

@csrf_exempt
@require_http_methods(["POST"])
def mpesa_callback(request):
    # Always acknowledge Safaricom without exposing customer credentials.
    ack = JsonResponse({"ResultCode": 0, "ResultDesc": "Accepted"})

    try:
        data = json.loads(request.body.decode("utf-8"))
        result = data.get("Body", {}).get("stkCallback", {})

        result_code = result.get("ResultCode")
        checkout_id = result.get("CheckoutRequestID")

        if not checkout_id:
            logger.warning("M-Pesa callback missing CheckoutRequestID")
            return ack

        # Payment failed: record failure, but do not activate the customer.
        if result_code != 0:
            Payment.objects.filter(
                checkout_request_id=checkout_id,
                status="pending",
            ).update(
                status="failed",
                router_sync_status="not_required",
            )
            logger.warning("M-Pesa payment failed for checkout_id=%s", checkout_id)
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

        payment_id = None
        customer = None

        # Complete payment and activate customer exactly once.
        with transaction.atomic():
            payment = (
                Payment.objects.select_for_update()
                .select_related("customer", "package")
                .filter(
                    checkout_request_id=checkout_id,
                    status="pending",
                )
                .first()
            )

            if not payment:
                logger.info(
                    "Duplicate or unknown callback: checkout_id=%s",
                    checkout_id,
                )
                return ack

            payment.status = "completed"
            payment.mpesa_code = receipt
            payment.completed_at = timezone.now()
            payment.save(
                update_fields=["status", "mpesa_code", "completed_at"]
            )

            package = payment.package

            if not package:
                logger.error(
                    "Payment %s completed but has no package. Manual intervention required.",
                    payment.id,
                )
                return ack

            customer = activate_customer(payment.customer, package)
            payment_id = payment.id

        # The transaction has committed. Now synchronize either service type.
        try:
            synced = sync_customer_to_router(customer)
        except Exception:
            logger.exception(
                "Router synchronization raised an exception for payment %s",
                payment_id,
            )
            synced = False

        sync_status = "succeeded" if synced else "failed"

        Payment.objects.filter(
            id=payment_id,
            status="completed",
        ).update(router_sync_status=sync_status)

        if synced:
            logger.info(
                "Router synchronization succeeded for payment %s",
                payment_id,
            )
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
    try:
        data = json.loads(request.body.decode("utf-8"))
    except json.JSONDecodeError:
        return JsonResponse({"status": "error", "message": "Invalid JSON"}, status=400)

    try:
        phone = data.get("phone_number")
        plan_id = data.get("plan_id")
        router_id = data.get("router_id", 2)
        account_number = data.get("account_number")

        if not phone or not plan_id:
            return JsonResponse(
                {"status": "error", "message": "Missing required fields"}, status=400
            )

        phone = normalize_phone(phone)

        # Package first: its service_type decides how the customer is resolved.
        package = None
        if str(plan_id).isdigit():
            package = Package.objects.filter(id=int(plan_id), is_active=True).first()
        if not package:
            package = Package.objects.filter(code=str(plan_id), is_active=True).first()
        if not package:
            logger.error("INVALID PACKAGE ID=%s", plan_id)
            return JsonResponse({"status": "error", "message": "Invalid plan"}, status=400)

        if package.service_type == "pppoe":
            # PPPoE subscribers are registered by you (admin), not auto-created.
            customer = None
            if account_number:
                customer = Customer.objects.filter(
                    account_number=account_number, service_type="pppoe"
                ).first()
            if not customer:
                customer = Customer.objects.filter(phone=phone, service_type="pppoe").first()
            if not customer:
                return JsonResponse(
                    {"status": "error", "message": "PPPoE account not found. Contact support."},
                    status=404,
                )
        else:
            customer = Customer.objects.filter(phone=phone, service_type="hotspot").first()
            if not customer:
                username = generate_account()
                while Customer.objects.filter(account_number=username).exists() or \
                        Customer.objects.filter(username=username).exists():
                    username = generate_account()

                customer = Customer.objects.create(
                    tenant=package.tenant,
                    phone=phone,
                    username=username,
                    password="1234",
                    account_number=username,
                    router_id=router_id,
                    service_type="hotspot",
                )
                logger.info("NEW HOTSPOT CUSTOMER CREATED: %s", username)

        # STK push BEFORE creating the payment row (same order as before).
        stk_response = stk_push(phone, package.price, customer.account_number)
        logger.info("STK RESPONSE: %s", stk_response)

        checkout_id = stk_response.get("CheckoutRequestID")
        if not checkout_id:
            logger.error("STK PUSH FAILED - no CheckoutRequestID: %s", stk_response)
            return JsonResponse({"status": "error", "message": "STK Push failed"}, status=500)

        Payment.objects.create(
            tenant=customer.tenant,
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
            "username": _credentials(customer)[0],
            "service_type": customer.service_type,
        })

    except Exception:
        logger.exception("GRANT ERROR")
        return JsonResponse({"status": "error", "message": "Server error"}, status=500)


# ===== VERIFY: poll payment status (read-only) =====
# Activation happens ONLY in the callback. The old verify also activated, which
# would double-extend PPPoE time now that renewals stack.

@csrf_exempt
@require_http_methods(["POST"])
def verify(request):
    try:
        data = json.loads(request.body.decode("utf-8"))
    except json.JSONDecodeError:
        return JsonResponse({"Status": "danger", "Message": "Invalid JSON"}, status=400)

    try:
        account_number = data.get("account_number")
        checkout_id = data.get("checkout_request_id")

        if not account_number:
            return JsonResponse(
                {"Status": "danger", "Message": "Account number required"}, status=400
            )

        customer = Customer.objects.filter(account_number=account_number).first()
        if not customer:
            return JsonResponse({"Status": "danger", "Message": "Account not found"}, status=404)

        if checkout_id:
            payment = Payment.objects.filter(
                customer=customer, checkout_request_id=checkout_id
            ).first()
        else:
            # Legacy fallback: most recent completed payment.
            payment = Payment.objects.filter(
                customer=customer, status="completed"
            ).order_by("-completed_at").first()

        if payment and payment.status == "completed":
            customer.refresh_from_db()
            username, password = _credentials(customer)
            return JsonResponse({
                "Status": "success",
                "username": username,
                "tyhK": password,
                "service_type": customer.service_type,
                "expires": customer.expiry_date.isoformat() if customer.expiry_date else None,
            })

        if payment and payment.status == "failed":
            return JsonResponse({
                "Status": "danger",
                "Message": "Payment was not successful. Please try again.",
            })

        return JsonResponse({"Status": "pending", "Message": "Payment verification in progress"})

    except Exception:
        logger.exception("VERIFY ERROR")
        return JsonResponse({"Status": "danger", "Message": "Server error"}, status=500)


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
        username = (
            request.GET.get("username")
            or request.POST.get("username")
            or request.GET.get("user")
        )
        link_login = request.GET.get("link-login") or request.POST.get("link_login")

        if not username:
            return HttpResponse("DENY")

        customer = Customer.objects.filter(username=username).first()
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
    username = request.GET.get("username")
    customer = Customer.objects.filter(username=username, is_active=True).first()
    if customer:
        return HttpResponse("ALLOW")
    return HttpResponse("DENY")


# ===== VOUCHER REDEMPTION =====

@csrf_exempt
@require_http_methods(["POST"])
def redeem_voucher(request):
    from datetime import timedelta
    from .mikrotik import create_user, enable_user

    try:
        data = json.loads(request.body)
        voucher_code = data.get("voucher_code")
        router_id = data.get("router_id", 2)

        if not voucher_code:
            return JsonResponse(
                {"status": "error", "message": "Voucher code required"}, status=400
            )

        if voucher_code == "FREE123":
            username = generate_account()
            Customer.objects.create(
                tenant=default_tenant(),
                phone="voucher",
                username=username,
                password="1234",
                account_number=voucher_code,
                is_active=True,
                expiry_date=timezone.now() + timedelta(days=1),
                router_id=router_id,
                service_type="hotspot",
            )
            create_user(username, "1234", "default")
            enable_user(username, router_id)
            return JsonResponse({"status": "success", "username": username, "tyhK": "1234"})

        return JsonResponse({"status": "error", "message": "Invalid voucher code"}, status=400)

    except Exception as e:
        logger.error(f"Voucher error: {e}")
        return JsonResponse({"status": "error", "message": "Server error"}, status=500)


# ===== MPESA CODE REDEMPTION =====
# Lets a customer who already paid get their credentials back (e.g. new device).
# It does NOT extend expiry: the old version added fresh time on every redeem, so
# one M-Pesa code could be reused for unlimited free access.

@csrf_exempt
@require_http_methods(["POST"])
def redeem_mpesa_code(request):
    try:
        data = json.loads(request.body)
        mpesa_code = (data.get("mpesa_code") or "").strip().upper()

        if not mpesa_code:
            return JsonResponse(
                {"status": "error", "message": "M-Pesa code required"}, status=400
            )

        payment = (
            Payment.objects.select_related("customer")
            .filter(mpesa_code=mpesa_code)
            .first()
        )
        if not payment:
            return JsonResponse(
                {"status": "error", "message": "Invalid or unknown M-Pesa code"}, status=404
            )

        if payment.status != "completed":
            return JsonResponse(
                {"status": "error", "message": "Payment not completed"}, status=400
            )

        customer = payment.customer
        if not customer.package:
            return JsonResponse(
                {"status": "error", "message": "No package assigned"}, status=400
            )

        if not customer.is_active or customer.is_expired():
            return JsonResponse(
                {"status": "error", "message": "This code's package has expired"}, status=400
            )

        # Make sure the router has the account (idempotent).
        if not sync_customer_to_router(customer):
            return JsonResponse(
                {"status": "error", "message": "Could not reach the router, try again"},
                status=502,
            )

        username, password = _credentials(customer)
        return JsonResponse({
            "status": "success",
            "username": username,
            "tyhK": password,
            "service_type": customer.service_type,
        })

    except Exception:
        logger.exception("M-Pesa redemption error")
        return JsonResponse({"status": "error", "message": "Server error"}, status=500)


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
