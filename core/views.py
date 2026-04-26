from django.shortcuts import render
from django.http import JsonResponse, HttpResponseRedirect, HttpResponse
from .models import Customer, Payment, Package
from .mikrotik import enable_user, create_user, disable_user
from datetime import timedelta
from django.utils import timezone
import json, random, string
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from .mpesa import stk_push
from datetime import datetime
import logging
import traceback
import sys
from .mikrotik_status_checker import MikroTikAPI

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
    return ''.join(random.choices(string.ascii_uppercase + string.digits, k=8))


def home(request):
    return HttpResponse("ISP Billing System is Running 🚀")


# ===== M-PESA CALLBACK =====

@csrf_exempt
@require_http_methods(["POST"])
def mpesa_callback(request):
    logger.error("🔥🔥 CALLBACK HIT 🔥🔥")
    logger.error("RAW: %s", request.body)

    try:
        data = json.loads(request.body.decode("utf-8"))
        result = data.get('Body', {}).get('stkCallback', {})

        result_code = result.get('ResultCode')
        checkout_request_id = result.get('CheckoutRequestID')

        if result_code != 0:
            logger.warning(f"M-Pesa FAILED: {result}")
            # Mark payment as failed
            Payment.objects.filter(
                checkout_request_id=checkout_request_id,
                status="pending"
            ).update(status="failed")
            return JsonResponse({"status": "failed"})

        metadata = result.get('CallbackMetadata', {}).get('Item', [])

        def get_value(name):
            return next((i['Value'] for i in metadata if i['Name'] == name), None)

        amount = get_value('Amount')
        phone = get_value('PhoneNumber')
        mpesa_code = get_value('MpesaReceiptNumber')

        if not phone:
            logger.error("Missing phone in callback")
            return JsonResponse({"status": "error"})

        phone = normalize_phone(phone)
        logger.error(f"PAYMENT SUCCESS PHONE={phone} AMOUNT={amount} CODE={mpesa_code}")

        # ✅ Find payment by checkout_request_id (most reliable)
        payment = Payment.objects.filter(
            checkout_request_id=checkout_request_id,
            status="pending"
        ).first()

        if not payment:
            logger.error(f"❌ Payment not found for checkout_id={checkout_request_id}")
            return JsonResponse({"status": "error", "message": "Payment not found"})

        payment.status = "completed"
        payment.mpesa_code = mpesa_code
        payment.completed_at = timezone.now()
        payment.save()

        logger.error(f"✅ PAYMENT UPDATED: id={payment.id}")

        # Assign package
        package = Package.objects.filter(code=payment.plan_id).first()

        if not package:
            logger.error(f"❌ No package found for plan_id={payment.plan_id}")
            return JsonResponse({"status": "error", "message": "Package not found"})

        #customer.package = package

        # 🔥 4. Activate user
        customer = payment.customer
        customer.package = package
        customer.is_active = True
        customer.expiry_date = timezone.now() + timedelta(days=customer.package.duration_days)
        customer.save()

        logger.error(f"✅  User package  activated    : id={payment.id}")

        username = customer.username
        password = customer.password
         # 🔥 5. MikroTik sync
       # if not hotspot_user_exists(username):
        try:
            created = create_user(username, password, customer.router_id)
            enabled = enable_user(username, customer.router_id)
            #enable_user(username)
        except Exception as e:
            logger.warning(f"MikroTik skipped: {e}")

        if created and enabled:
            logger.info(f"✅ MikroTik USER CREATED SUCCESSFULLY: id={payment.id}")
        else:
            logger.error(f"❌ MikroTik FAILED for payment id={payment.id}")

        return JsonResponse({
            "status": "success",
            "username": username,
            "tyhK": password
        })


    except Exception as e:
        logger.error(f"M-Pesa callback error: {e}")
        logger.error(traceback.format_exc())
        return JsonResponse({"status": "error", "message": str(e)})


# ===== GRANT — Initiate Payment =====

@csrf_exempt
@require_http_methods(["POST"])
def grant(request):
    logger.error(">>> GRANT HIT")
    logger.error("RAW BODY: %s", request.body)

    try:
        data = json.loads(request.body.decode("utf-8"))
        logger.error("PARSED DATA: %s", data)

        phone = data.get("phone_number")
        plan_id = data.get("plan_id")
        router_id = data.get("router_id", 2)
        account_number = data.get("account_number")

        logger.error("FIELDS phone=%s plan=%s router=%s account=%s", phone, plan_id, router_id, account_number)

        if not phone or not plan_id:
            logger.error("MISSING REQUIRED FIELDS")
            return JsonResponse({"status": "error", "message": "Missing required fields"}, status=400)

        phone = normalize_phone(phone)

        # ✅ Get or create customer
        customer = Customer.objects.filter(phone=phone).first()

        if customer:
            logger.error(f"EXISTING CUSTOMER: {customer.username}")
        else:
            username = generate_account()
            while Customer.objects.filter(account_number=username).exists():
                username = generate_account()

            customer = Customer.objects.create(
                phone=phone,
                username=username,
                password="1234",
                account_number=username,
                router_id=router_id,
            )
            logger.error(f"NEW CUSTOMER CREATED: {username}")

        # ✅ Package lookup
        try:
            package = Package.objects.filter(id=plan_id, is_active=True).first()
            if not package:
                # fallback: try by code
                package = Package.objects.filter(code=str(plan_id), is_active=True).first()

            if not package:
                logger.error("INVALID PACKAGE ID=%s", plan_id)
                return JsonResponse({"status": "error", "message": "Invalid plan"}, status=400)

        except Exception as e:
            logger.error("PACKAGE ERROR: %s", str(e))
            return JsonResponse({"status": "error", "message": "Package lookup failed"}, status=500)

        logger.error("PACKAGE FOUND: %s price=%s", package, package.price)

        # ✅ Initiate STK Push BEFORE creating payment
        stk_response = stk_push(phone, package.price, customer.account_number)
        logger.error(f"STK RESPONSE: {stk_response}")

        checkout_id = stk_response.get("CheckoutRequestID")

        if not checkout_id:
            logger.error("STK PUSH FAILED - no CheckoutRequestID")
            return JsonResponse({"status": "error", "message": "STK Push failed"}, status=500)

        logger.error(f"STK ID: {checkout_id}")

        # ✅ Create payment record with checkout_id
        payment = Payment.objects.create(
            customer=customer,
            amount=package.price,
            plan_id=plan_id,
            router_id=router_id,
            status="pending",
            checkout_request_id=checkout_id
        )

        logger.error("PAYMENT CREATED id=%s", payment.id)

        return JsonResponse({
            "status": "success",
            "message": "Payment processing initiated",
            # ✅ Return checkout_id so frontend can poll with it
            "checkout_request_id": checkout_id,
            "account_number": customer.account_number,
            "username": customer.username,
        })

    except json.JSONDecodeError:
        logger.error("INVALID JSON BODY")
        return JsonResponse({"status": "error", "message": "Invalid JSON"}, status=400)

    except Exception as e:
        logger.error("GRANT ERROR: %s\n%s", str(e), traceback.format_exc())
        return JsonResponse({"status": "error", "message": str(e)}, status=500)


# ===== VERIFY — Poll Payment Status =====
#
# KEY FIX: Frontend now sends checkout_request_id.
# We match on (customer + checkout_request_id + status=completed).
# This prevents finding stale old completed payments.

@csrf_exempt
@require_http_methods(["POST"])
def verify(request):
    logger.error(">>> VERIFY HIT")
    logger.error("RAW BODY: %s", request.body)

    try:
        data = json.loads(request.body.decode("utf-8"))
        account_number = data.get("account_number")
        checkout_request_id = data.get("checkout_request_id")  # ✅ NEW

        logger.error("ACCOUNT=%s CHECKOUT_ID=%s", account_number, checkout_request_id)

        if not account_number:
            return JsonResponse({"Status": "danger", "Message": "Account number required"}, status=400)

        customer = Customer.objects.filter(account_number=account_number).first()
        if not customer:
            logger.error("❌ CUSTOMER NOT FOUND")
            return JsonResponse({"Status": "danger", "Message": "Account not found"}, status=404)

        # ✅ Filter by checkout_request_id if provided (prevents finding old payments)
        if checkout_request_id:
            payment = Payment.objects.filter(
                customer=customer,
                checkout_request_id=checkout_request_id,
                status="completed",
            ).first()
        else:
            # fallback (legacy): most recent completed payment
            payment = Payment.objects.filter(
                customer=customer,
                status="completed",
            ).order_by('-completed_at').first()

        if payment:
            logger.error(f"✅ PAYMENT FOUND id={payment.id}")

            # ✅ Activate customer on MikroTik
            if not customer.is_active:
                logger.error("🔄 ACTIVATING CUSTOMER...")

                try:
                    package = Package.objects.get(id=payment.plan_id)
                    duration_days = getattr(package, 'duration_days', 1)
                except Package.DoesNotExist:
                    logger.error("⚠️ PACKAGE NOT FOUND, USING 1 DAY")
                    duration_days = 1

                customer.is_active = True
                customer.expiry_date = timezone.now() + timedelta(days=duration_days)
                customer.save()

                try:
                    create_user(customer.username, customer.password, customer.router_id)
                    enable_user(customer.username, customer.router_id)
                    logger.error(f"✅ USER ENABLED ON MIKROTIK: {customer.username}")
                except Exception as e:
                    logger.error(f"❌ MIKROTIK ERROR: {e}")

            return JsonResponse({
                "Status": "success",
                "username": customer.username,
                "tyhK": customer.password,
            })

        # ✅ Check if payment explicitly failed
        failed_payment = None
        if checkout_request_id:
            failed_payment = Payment.objects.filter(
                customer=customer,
                checkout_request_id=checkout_request_id,
                status="failed",
            ).first()

        if failed_payment:
            logger.error("❌ PAYMENT FAILED")
            return JsonResponse({"Status": "danger", "Message": "Payment was not successful. Please try again."})

        logger.error("⏳ PAYMENT PENDING")
        return JsonResponse({"Status": "pending", "Message": "Payment verification in progress"})

    except json.JSONDecodeError:
        return JsonResponse({"Status": "danger", "Message": "Invalid JSON"}, status=400)

    except Exception as e:
        logger.error(f"❌ VERIFY ERROR: {e}\n{traceback.format_exc()}")
        return JsonResponse({"Status": "danger", "Message": str(e)}, status=500)


# ===== DEACTIVATE EXPIRED =====

@csrf_exempt
@require_http_methods(["POST"])
def deactivate_expired(request):
    try:
        now = timezone.now()
        expired = Customer.objects.filter(is_active=True, expiry_date__lt=now)

        count = 0
        for customer in expired:
            customer.is_active = False
            customer.save()
            try:
                disable_user(customer.username, customer.router_id)
                count += 1
            except Exception as e:
                logger.error(f"Failed to disable {customer.username}: {e}")

        return JsonResponse({"status": "success", "deactivated": count})

    except Exception as e:
        logger.error(f"Deactivation error: {e}")
        return JsonResponse({"status": "error", "message": str(e)}, status=500)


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
            request.GET.get("username") or
            request.POST.get("username") or
            request.GET.get("user")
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
            disable_user(customer.username, customer.router_id)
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

#VERSION 1
# ===== VOUCHER REDEMPTION =====

@csrf_exempt
@require_http_methods(["POST"])
def redeem_voucher(request):
    try:
        data = json.loads(request.body)
        voucher_code = data.get("voucher_code")
        router_id = data.get("router_id", 2)

        if not voucher_code:
            return JsonResponse({"status": "error", "message": "Voucher code required"}, status=400)

        if voucher_code == "FREE123":
            username = generate_account()
            customer = Customer.objects.create(
                phone="voucher",
                username=username,
                password="1234",
                account_number=voucher_code,
                is_active=True,
                expiry_date=timezone.now() + timedelta(days=1),
                router_id=router_id
            )
            create_user(username, "1234", router_id)
            enable_user(username, router_id)
            return JsonResponse({"status": "success", "username": username, "tyhK": "1234"})

        return JsonResponse({"status": "error", "message": "Invalid voucher code"}, status=400)

    except Exception as e:
        logger.error(f"Voucher error: {e}")
        return JsonResponse({"status": "error", "message": str(e)}, status=500)

#VERSION 1
# ===== MPESA CODE REDEMPTION =====
"""
@csrf_exempt
@require_http_methods(["POST"])
def redeem_mpesa_code(request):
    try:
        data = json.loads(request.body)
        mpesa_code = data.get("mpesa_code")

        if not mpesa_code:
            return JsonResponse({"status": "error", "message": "M-Pesa code required"}, status=400)

        username = generate_account()
        customer = Customer.objects.create(
            phone="mpesa",
            username=username,
            password="1234",
            account_number=mpesa_code,
            is_active=True,
            expiry_date=timezone.now() + timedelta(days=1)
        )
        create_user(username, "1234", 2)
        enable_user(username, 2)

        return JsonResponse({"status": "success", "username": username, "tyhK": "1234"})

    except Exception as e:
        logger.error(f"M-Pesa redemption error: {e}")
        return JsonResponse({"status": "error", "message": str(e)}, status=500)

"""

@csrf_exempt
@require_http_methods(["POST"])
def redeem_mpesa_code(request):
    try:
        data = json.loads(request.body)
        mpesa_code = data.get("mpesa_code")

        if not mpesa_code:
            return JsonResponse({
                "status": "error",
                "message": "M-Pesa code required"
            }, status=400)

        # 🔍 1. Find payment
        payment = Payment.objects.filter(mpesa_code=mpesa_code).first()

        if not payment:
            return JsonResponse({
                "status": "error",
                "message": "Invalid or unknown M-Pesa code"
            }, status=404)

        if payment.status != "completed":
            return JsonResponse({
                "status": "error",
                "message": "Payment not completed"
            }, status=400)

        # 🔥 2. Get customer from payment (NO CREATION HERE)
        customer = payment.customer

        if not customer:
            return JsonResponse({
                "status": "error",
                "message": "No customer linked to this payment"
            }, status=400)

        # 🔥 3. Ensure package exists
        if not customer.package:
            return JsonResponse({
                "status": "error",
                "message": "No package assigned"
            }, status=400)

        # 🔥 4. Activate user
        customer.is_active = True
        customer.expiry_date = timezone.now() + timedelta(days=customer.package.duration_days)
        customer.save()

        username = customer.username
        password = customer.password

        # 🔥 5. MikroTik sync
       # if not hotspot_user_exists(username):
        create_user(username, password, customer.router_id)

        enable_user(username, customer.router_id)

        return JsonResponse({
            "status": "success",
            "username": username,
            "tyhK": password
        })

    except Exception as e:
        logger.error(f"M-Pesa redemption error: {e}")
        return JsonResponse({
            "status": "error",
            "message": "Server error"
        }, status=500)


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
    MIKROTIK_HOST = "154.159.238.89"
    MIKROTIK_USERNAME = "fela"
    MIKROTIK_PASSWORD = "1234"
    MIKROTIK_PORT = 8728

    try:
        api = MikroTikAPI(MIKROTIK_HOST, MIKROTIK_USERNAME, MIKROTIK_PASSWORD, MIKROTIK_PORT)

        if not api.connect():
            return JsonResponse({'status': 'error', 'message': 'Failed to connect to MikroTik'}, status=500)

        if not api.send_command('/login', {'name': MIKROTIK_USERNAME, 'password': MIKROTIK_PASSWORD}):
            api.disconnect()
            return JsonResponse({'status': 'error', 'message': 'Authentication failed'}, status=401)

        data = {
            'identity': api.get_system_identity(),
            'interfaces': api.get_interface_status(),
            'ip_addresses': api.get_ip_address(),
            'hotspot_users': api.get_hotspot_users(),
            'hotspot_active': api.get_hotspot_active(),
            'timestamp': datetime.now().isoformat()
        }
        api.disconnect()

        return JsonResponse({'status': 'success', 'data': data})

    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)