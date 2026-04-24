from django.shortcuts import render
from django.http import JsonResponse, HttpResponseRedirect, HttpResponse
from .models import Customer, Payment, Package
from .mikrotik import enable_user, create_user, disable_user
from datetime import timedelta
from django.utils import timezone
import json, random, string
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from rest_framework.decorators import api_view
from rest_framework.response import Response
from rest_framework import status
from .mpesa import stk_push
from datetime import datetime
import logging
import traceback
from .mikrotik_status_checker import MikroTikAPI
logger = logging.getLogger(__name__)

def home(request):
    return HttpResponse("ISP Billing System is Running 🚀")

def get_customer_by_phone(phone):
    phone = str(phone).replace("+254", "0")
    return Customer.objects.filter(phone=phone).first()

def normalize_phone(phone):
    """Normalize phone number to international format"""
    phone = str(phone).strip()

    if phone.startswith("+"):
        phone = phone.replace("+", "")

    if phone.startswith("254"):
        return phone

    if phone.startswith("0"):
        return "254" + phone[1:]

    return phone

def get_item(metadata, name):
    return next((i['Value'] for i in metadata if i['Name'] == name), None)

def generate_account():
    """Generate unique account number"""
    return ''.join(random.choices(string.ascii_uppercase + string.digits, k=8))

# ===== M-PESA CALLBACK (FIXED) =====

@csrf_exempt
@require_http_methods(["POST"])
def mpesa_callback(request):
    logger.error("🔥🔥 CALLBACK HIT 🔥🔥")
    logger.error("RAW: %s", request.body)

    try:
        data = json.loads(request.body.decode("utf-8"))
        logger.error(f"M-PESA CALLBACK RAW: {data}")

        result = data.get('Body', {}).get('stkCallback', {})

        result_code = result.get('ResultCode')
        checkout_request_id = result.get('CheckoutRequestID')

        # ❌ FAILED PAYMENT
        if result_code != 0:
            logger.warning(f"M-Pesa FAILED: {result}")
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

        logger.error(f"PAYMENT SUCCESS PHONE={phone} AMOUNT={amount}")

        # 🔥 FIND PAYMENT USING CHECKOUT ID FIRST (BEST PRACTICE)
        payment = Payment.objects.filter(
            checkout_request_id=checkout_request_id,
            status="pending"
        ).first()

        # fallback (if not stored)
        if not payment:
            customer = Customer.objects.filter(phone=phone).first()
            if not customer:
                logger.error(f"Customer not found: {phone}")
                return JsonResponse({"status": "error"})

            payment = Payment.objects.filter(
                checkout_request_id=checkout_request_id,
                status="pending"
            ).order_by('-id').first()

        if payment:
            payment.status = "completed"
            payment.mpesa_code = mpesa_code
            payment.completed_at = timezone.now()
            payment.checkout_request_id = checkout_request_id
            payment.save()

            logger.error(f"PAYMENT UPDATED: {payment.id}")

        return JsonResponse({"status": "success"})

    except Exception as e:
        logger.error(f"M-Pesa callback error: {e}")
        return JsonResponse({"status": "error", "message": str(e)})

# ===== MANAGEMENT COMMANDS =====

@csrf_exempt
@require_http_methods(["POST"])
def deactivate_expired(request):
    """Deactivate expired users (call periodically)"""
    try:
        now = timezone.now()
        expired = Customer.objects.filter(
            is_active=True,
            expiry_date__lt=now
        )

        count = 0
        for customer in expired:
            customer.is_active = False
            customer.save()
            try:
                disable_user(customer.username, customer.router_id)
                count += 1
            except Exception as e:
                logger.error(f"Failed to disable {customer.username}: {e}")

        logger.info(f"Deactivated {count} expired users")

        return JsonResponse({
            "status": "success",
            "deactivated": count
        })

    except Exception as e:
        logger.error(f"Deactivation error: {e}")
        return JsonResponse({
            "status": "error",
            "message": str(e)
        }, status=500)

# ===== HOTSPOT LOGIN VIEWS =====

@csrf_exempt
@require_http_methods(["GET"])
def hotspot_login(request):
    """Render hotspot login page"""
    try:
        # Get MikroTik parameters
        dst = request.GET.get("dst", "")
        link_login = request.GET.get("link-login", "")
        link_orig = request.GET.get("link-orig", "")
        username = request.GET.get("username", "")

        context = {
            "dst": dst,
            "link_login": link_login,
            "link_orig": link_orig,
            "username": username,
        }

        return render(request, "hotspot_login.html", context)
    except Exception as e:
        logger.error(f"Hotspot login error: {e}")
        return HttpResponse("Error loading login page")

# ===== AUTHENTICATION FOR MIKROTIK =====

@csrf_exempt
@require_http_methods(["GET", "POST"])
def authenticate_user(request):
    """Authenticate user for MikroTik login"""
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


# ===== PAYMENT PROCESSING =====
"""
@csrf_exempt
@require_http_methods(["POST"])
def grant(request):
    logger.error("RAW BODY: %s", request.body)
    print("RAW BODY:", request.body , flush=True) #1

  #  Initiate payment process
  #  Expected: phone_number, plan_id, router_id, account_number

    try:
        data = json.loads(request.body.decode("utf-8"))
        print("PARSED DATA:", data , flush=True) #2

        phone = data.get("phone_number")
        plan_id = data.get("plan_id")
        router_id = data.get("router_id", 2)
        account_number = data.get("account_number")

        print("PHONE:", phone , flush=True) #3
        print("PLAN_ID:", plan_id , flush=True) #4
        print("ROUTER_ID:", router_id , flush=True) #5
        print("ACCOUNT:", account_number , flush=True) #6

        if not phone or not plan_id:
            print("❌ MISSING DATA DETECTED",  flush=True) #7
            return JsonResponse({
                "status": "error",
                "message": "Missing required fields"
            }, status=400)

        # Normalize phone
        phone = normalize_phone(phone)

        # Check if customer exists
        customer = Customer.objects.filter(phone=phone).first()

        if not customer:
            # Create new customer
            username = account_number or generate_account()
            print("CREATING CUSTOMER...", flush=True)  #8
            customer = Customer.objects.create(
                phone=phone,
                username=username,
                password="1234",
                account_number=account_number or username,
                router_id=router_id,
            )

            print("customer CREATED", flush=True) #9


        # Get package and create payment
        try:
            print("LOOKING FOR PACKAGE ID:", plan_id, flush=True) #10
            package = Package.objects.get(id=(plan_id))
            print("PACKAGE FOUND:", package, flush=True) #11
        except Package.DoesNotExist:
            return JsonResponse({
                "status": "error",
                "message": "Invalid plan"
            }, status=400)

        # Create payment record
        print("CREATING PAYMENTS...", flush=True)  #14
        payment = Payment.objects.create(
            customer=customer,
            amount=package.price,
            plan_id=plan_id,
            router_id=router_id,
            status="pending"
        )

        print("PAYMENTS CREATED...", flush=True)  #15

        logger.info(f"Payment initiated: {customer.phone} - Plan {plan_id}")

        return JsonResponse({
            "status": "success",
            "message": "Payment processing initiated",
            "account_number": customer.account_number,
            "username": customer.username,
        })

    except json.JSONDecodeError:
        return JsonResponse({
            "status": "error",
            "message": "Invalid JSON"
        }, status=400)
    except Exception as e:
        print("❌ ERROR:", str(e), flush=True)   #12
        print(traceback.format_exc(), flush=True)  #13
        logger.error(f"Grant error: {e}")
        return JsonResponse({
            "status": "error",
            "message": str(e)
        }, status=500)

"""

# ===== PAYMENT PROCESSING =====

#import json
#import traceback
import sys
import logging

logger = logging.getLogger(__name__)


@csrf_exempt
@require_http_methods(["POST"])
def grant(request):

    # 🔴 RAW REQUEST
    logger.error(">>> GRANT HIT")
    logger.error("RAW BODY: %s", request.body)
    print("RAW BODY:", request.body, flush=True)
    sys.stdout.flush()

    try:
        # 🔵 PARSE JSON
        data = json.loads(request.body.decode("utf-8"))

        logger.error("PARSED DATA: %s", data)
        print("PARSED DATA:", data, flush=True)

        # 🔵 EXTRACT FIELDS
        phone = data.get("phone_number")
        plan_id = data.get("plan_id")
        router_id = data.get("router_id", 2)
        account_number = data.get("account_number")

        print("PHONE:", phone, flush=True)
        print("PLAN_ID:", plan_id, flush=True)
        print("ROUTER_ID:", router_id, flush=True)
        print("ACCOUNT:", account_number, flush=True)

        logger.error(
            "FIELDS phone=%s plan=%s router=%s account=%s",
            phone, plan_id, router_id,account_number
        )

        # ❌ VALIDATION
        if not phone or not plan_id:
            print("❌ MISSING DATA", flush=True)
            logger.error("MISSING REQUIRED FIELDS")

            return JsonResponse({
                "status": "error",
                "message": "Missing required fields"
            }, status=400)

        # 🔵 NORMALIZE PHONE
        phone = normalize_phone(phone)

        # 🔵 CHECK CUSTOMER
        customer = Customer.objects.filter(phone=phone).first()

        if customer:
            logger.error(f"EXISTING CUSTOMER: {customer.username}")

        else:
            # ❌ DO NOT TRUST FRONTEND account_number
            username = generate_account()
            #username=account_number

            # 🔒 ensure UNIQUE
            while Customer.objects.filter(account_number=username).exists():
                username = generate_account()
                #username=account_number

            customer = Customer.objects.create(
                phone=phone,
                username=username,
                password="1234",
                account_number=username,
                router_id=router_id,
            )

            logger.error(f"NEW CUSTOMER CREATED: {username}")
            #logger.error("CUSTOMER CREATED id=%s", customer.id)

        # 🔵 PACKAGE LOOKUP (SAFE)
        print("LOOKING FOR PACKAGE:", plan_id, flush=True)

        try:
            package = Package.objects.filter(code=plan_id, is_active=True).first()

            if not package:
                print("❌ INVALID PACKAGE", flush=True)
                logger.error("INVALID PACKAGE ID=%s", plan_id)

                return JsonResponse({
                    "status": "error",
                    "message": "Invalid plan"
                }, status=400)

        except Exception as e:
            print("PACKAGE ERROR:", str(e), flush=True)
            logger.error("PACKAGE ERROR: %s", str(e))
            return JsonResponse({
                "status": "error",
                "message": "Package lookup failed"
            }, status=500)

        print("PACKAGE FOUND:", package, flush=True)

        # 🔵 PAYMENT CREATION
        print("CREATING PAYMENT...", flush=True)
        logger.error("CREATING PAYMENT customer=%s", customer.id)

        stk_response = stk_push(phone, package.price, customer.account_number)
        logger.error(f"STK INITIATED: {stk_response}")


        checkout_id  = stk_response.get("CheckoutRequestID")
        logger.error(f"STK ID: {checkout_id}")

        payment = Payment.objects.create(
            customer=customer,
            amount=package.price,
            plan_id=plan_id,
            router_id=router_id,
            status="pending",
            checkout_request_id=checkout_id
        )

        payment.save()

        print("PAYMENT CREATED:", payment.id, flush=True)
        logger.error("PAYMENT CREATED id=%s", payment.id)

        #stk_response = stk_push(phone, package.price, customer.account_number)

        #logger.error(f"STK INITIATED: {stk_response}")

        #checkout_request_id = stk_response.get("CheckoutRequestID")
        #payment.checkout_request_id = CheckoutRequestID
       # payment.save()

        #logger.error(f"STK ID: {CheckoutRequestID}")

        return JsonResponse({
            "status": "success",
            "message": "Payment processing initiated",
            "checkout_request_id": checkout_id,
            "account_number": customer.account_number,
            "username": customer.username,
        })

    # 🔴 JSON ERROR
    except json.JSONDecodeError:
        print("❌ INVALID JSON", flush=True)
        logger.error("INVALID JSON BODY")

        return JsonResponse({
            "status": "error",
            "message": "Invalid JSON"
        }, status=400)

    # 🔴 GLOBAL ERROR HANDLER
    except Exception as e:
        print("❌ SYSTEM ERROR:", str(e), flush=True)
        print(traceback.format_exc(), flush=True)

        logger.error("GRANT ERROR: %s", str(e))
        logger.error(traceback.format_exc())

        return JsonResponse({
            "status": "error",
            "message": str(e)
        }, status=500)

"""
# -------------------------
# VERIFY PAYMENT (POLLING)
# -------------------------
@csrf_exempt
@require_http_methods(["POST"])
def verify(request):


    #Verify payment status (polling endpoint)
    #Expected: account_number
    #Returns: username, password if payment successful

    try:
        data = json.loads(request.body.decode("utf-8"))
        account_number = data.get("account_number")

        if not account_number:
            return JsonResponse({
                "Status": "danger",
                "Message": "Account number required"
            }, status=400)

        customer = Customer.objects.get(account_number=account_number)

        # Check if payment was completed
        payment = Payment.objects.filter(
            customer=customer,
            status="completed"
        ).latest('created_at')

        if payment and payment.completed_at:
            # Payment successful - activate on MikroTik
            if not customer.is_active:
                customer.is_active = True
                customer.expiry_date = timezone.now() + timedelta(days=customer.package.duration_days)
                customer.save()

                try:
                    create_user(customer.username, customer.password, customer.router_id)
                    enable_user(customer.username, customer.router_id)
                    logger.info(f"User activated: {customer.username}")
                except Exception as e:
                    logger.error(f"MikroTik activation error: {e}")

            return JsonResponse({
                "Status": "success",
                "username": customer.username,
                "tyhK": customer.password,  # Note: 'tyhK' matches frontend expectation
            })

        # Payment still pending
        return JsonResponse({
            "Status": "pending",
            "Message": "Payment verification in progress"
        })

    except Customer.DoesNotExist:
        return JsonResponse({
            "Status": "danger",
            "Message": "Account not found"
        }, status=404)
    except Payment.DoesNotExist:
        return JsonResponse({
            "Status": "pending",
            "Message": "Payment pending"
        })
    except Exception as e:
        logger.error(f"Verify error: {e}")
        return JsonResponse({
            "Status": "danger",
            "Message": str(e)
        }, status=500)


"""

# -------------------------
# VERIFY PAYMENT (POLLING)
# -------------------------
@csrf_exempt
@require_http_methods(["POST"])
def verify(request):
    import json
    from django.utils import timezone
    from datetime import timedelta

    logger.error(">>> VERIFY HIT")
    logger.error("RAW BODY: %s", request.body)

    try:
        data = json.loads(request.body.decode("utf-8"))
        account_number = data.get("account_number")
        checkout_id = data.get("checkout_id")

        logger.error("ACCOUNT NUMBER: %s", account_number)

        if not account_number:
            return JsonResponse({
                "Status": "danger",
                "Message": "Account number required"
            }, status=400)

        # ✅ SAFE customer fetch
        customer = Customer.objects.filter(account_number=account_number).first()

        if not customer:
            logger.error("❌ CUSTOMER NOT FOUND")
            return JsonResponse({
                "Status": "danger",
                "Message": "Account not found"
            }, status=404)

        # ✅ SAFE payment fetch (no crash if none)
        payment= Payment.objects.filter(
                    customer=customer,
                    checkout_request_id=checkout_id,
                    status="completed",
                ).first()

        if payment:
            logger.error(f"✅ PAYMENT FOUND id={payment.id}")

            # Activate only once
            if not customer.is_active:
                logger.error("🔄 ACTIVATING CUSTOMER...")

                #package = Package.objects.get(id=payment.plan_id)

                # 🔥 FIX: get package from payment, NOT customer

                """
                try:
                    package = Package.objects.get(id=payment.plan_id)
                except Package.DoesNotExist:
                    logger.error("❌ INVALID PACKAGE IN PAYMENT")
                    return JsonResponse({
                        "Status": "danger",
                        "Message": "Invalid package in payment"
                    })

                customer.is_active = True
                customer.expiry_date = timezone.now() + timedelta(days=customer.package.duration_days)
                customer.save()

                """

                # 🔥 TEMP BYPASS (TESTING ONLY)
                #from datetime import timedelta

                logger.error("⚠️ BYPASSING PACKAGE CHECK")

                customer.is_active = True
                customer.expiry_date = timezone.now() + timedelta(hours=1)  # give 1hr test access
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
                "tyhK": customer.password
            })

        # ⏳ STILL WAITING
        logger.error("⏳ PAYMENT PENDING")
        return JsonResponse({
            "Status": "pending",
            "Message": "Payment verification in progress"
        })

    except json.JSONDecodeError:
        return JsonResponse({
            "Status": "danger",
            "Message": "Invalid JSON"
        }, status=400)

    except Exception as e:
        import traceback
        logger.error(f"❌ VERIFY ERROR: {e}")
        logger.error(traceback.format_exc())

        return JsonResponse({
            "Status": "danger",
            "Message": str(e)
        }, status=500)


# ===== VOUCHER REDEMPTION =====

@csrf_exempt
@require_http_methods(["POST"])
def redeem_voucher(request):
    """Redeem voucher code"""
    try:
        data = json.loads(request.body)
        voucher_code = data.get("voucher_code")
        router_id = data.get("router_id", 2)

        if not voucher_code:
            return JsonResponse({
                "status": "error",
                "message": "Voucher code required"
            }, status=400)

        # Validate voucher in your system
        # This is simplified - implement your own voucher logic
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

            return JsonResponse({
                "status": "success",
                "username": username,
                "tyhK": "1234"
            })

        return JsonResponse({
            "status": "error",
            "message": "Invalid voucher code"
        }, status=400)

    except Exception as e:
        logger.error(f"Voucher error: {e}")
        return JsonResponse({
            "status": "error",
            "message": str(e)
        }, status=500)

# ===== M-PESA CODE REDEMPTION =====

@csrf_exempt
@require_http_methods(["POST"])
def redeem_mpesa_code(request):
    """Redeem M-Pesa transaction code"""
    try:
        data = json.loads(request.body)
        mpesa_code = data.get("mpesa_code")

        if not mpesa_code:
            return JsonResponse({
                "status": "error",
                "message": "M-Pesa code required"
            }, status=400)

        # Validate M-Pesa code (you'd verify against M-Pesa API)
        username = generate_account()
        customer = Customer.objects.create(
            phone="mpesa",
            username=username,
            password="1234",
            account_number=mpesa_code,
            is_active=True,
            expiry_date=timezone.now() + timedelta(days=1)
        )

        create_user(username, "1234")
        enable_user(username)

        return JsonResponse({
            "status": "success",
            "username": username,
            "tyhK": "1234"
        })

    except Exception as e:
        logger.error(f"M-Pesa redemption error: {e}")
        return JsonResponse({
            "status": "error",
            "message": str(e)
        }, status=500)




# -------------------------
# MPESA REDEEM (SIMPLIFIED)
# -------------------------
@csrf_exempt
def mpesa_redeem(request):
    data = json.loads(request.body)

    code = data["mpesa_code"]

    username = generate_account()

    Customer.objects.create(
        phone="mpesa",
        username=username,
        password="1234",
        account_number=code,
        is_active=True
    )

    return JsonResponse({
        "status": "success",
        "username": username,
        "password": "1234"
    })


from django.http import JsonResponse, HttpResponse
from django.views.decorators.http import require_http_methods
import json
from .mikrotik_status_checker import MikroTikAPI
"""
@require_http_methods(["GET"])
def mikrotik_status(request):
    #Get MikroTik status via API

    # Your MikroTik credentials
    MIKROTIK_HOST = "154.159.238.89"
    MIKROTIK_USERNAME = "admin"  # Change this
    MIKROTIK_PASSWORD = "your_password"  # Change this
    MIKROTIK_PORT = 8728

    try:
        api = MikroTikAPI(MIKROTIK_HOST, MIKROTIK_USERNAME, MIKROTIK_PASSWORD, MIKROTIK_PORT)

        if not api.connect():
            return JsonResponse({
                'status': 'error',
                'message': 'Failed to connect to MikroTik'
            }, status=500)

        # Authenticate
        if not api.send_command('/login', {
            'name': MIKROTIK_USERNAME,
            'password': MIKROTIK_PASSWORD
        }):
            api.disconnect()
            return JsonResponse({
                'status': 'error',
                'message': 'Authentication failed'
            }, status=401)

        # Get data
        data = {
            'identity': api.get_system_identity(),
            'interfaces': api.get_interface_status(),
            'ip_addresses': api.get_ip_address(),
            'hotspot_users': api.get_hotspot_users(),
            'hotspot_active': api.get_hotspot_active(),
            'timestamp': datetime.now().isoformat()
        }

        api.disconnect()

        return JsonResponse({
            'status': 'success',
            'data': data
        })

    except Exception as e:
        return JsonResponse({
            'status': 'error',
            'message': str(e)
        }, status=500)
"""

from django.views.decorators.http import require_http_methods


@require_http_methods(["GET"])
def mikrotik_status(request):
    """Get MikroTik status via API"""

    # Your MikroTik credentials
    MIKROTIK_HOST = "154.159.238.89"
    MIKROTIK_USERNAME = "fela"  # Change this
    MIKROTIK_PASSWORD = "1234"  # Change this
    MIKROTIK_PORT = 8728

    try:
        api = MikroTikAPI(MIKROTIK_HOST, MIKROTIK_USERNAME, MIKROTIK_PASSWORD, MIKROTIK_PORT)

        if not api.connect():
            return JsonResponse({
                'status': 'error',
                'message': 'Failed to connect to MikroTik'
            }, status=500)

        # Authenticate
        if not api.send_command('/login', {
            'name': MIKROTIK_USERNAME,
            'password': MIKROTIK_PASSWORD
        }):
            api.disconnect()
            return JsonResponse({
                'status': 'error',
                'message': 'Authentication failed'
            }, status=401)

        # Get data
        data = {
            'identity': api.get_system_identity(),
            'interfaces': api.get_interface_status(),
            'ip_addresses': api.get_ip_address(),
            'hotspot_users': api.get_hotspot_users(),
            'hotspot_active': api.get_hotspot_active(),
            'timestamp': datetime.now().isoformat()
        }

        api.disconnect()

        return JsonResponse({
            'status': 'success',
            'data': data
        })

    except Exception as e:
        return JsonResponse({
            'status': 'error',
            'message': str(e)
        }, status=500)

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
                        document.getElementById('identity').innerHTML =
                            '<pre>' + JSON.stringify(json.data.identity, null, 2) + '</pre>';
                        document.getElementById('interfaces').innerHTML =
                            '<pre>' + JSON.stringify(json.data.interfaces, null, 2) + '</pre>';
                        document.getElementById('ip_addresses').innerHTML =
                            '<pre>' + JSON.stringify(json.data.ip_addresses, null, 2) + '</pre>';
                        document.getElementById('hotspot_active').innerHTML =
                            '<pre>Active Users: ' + json.data.hotspot_active.length + '</pre>';
                    } else {
                        document.getElementById('identity').innerHTML =
                            '<p class="text-red-500">Error: ' + json.message + '</p>';
                    }
                } catch (error) {
                    console.error('Error:', error);
                    document.getElementById('identity').innerHTML =
                        '<p class="text-red-500">Failed to load status</p>';
                }
            }

            function refreshStatus() {
                document.getElementById('identity').innerHTML = 'Loading...';
                document.getElementById('interfaces').innerHTML = 'Loading...';
                document.getElementById('ip_addresses').innerHTML = 'Loading...';
                document.getElementById('hotspot_active').innerHTML = 'Loading...';
                loadStatus();
            }

            // Load on page load
            loadStatus();

            // Refresh every 30 seconds
            setInterval(loadStatus, 30000);
        </script>
    </body>
    </html>
    '''
    return HttpResponse(html)