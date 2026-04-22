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
import json
import logging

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
    import random, string
    return ''.join(random.choices(string.ascii_uppercase + string.digits, k=8))

# ===== M-PESA CALLBACK =====

@csrf_exempt
@require_http_methods(["POST"])
def mpesa_callback(request):
    """
    M-Pesa payment callback
    """
    try:
        data = json.loads(request.body)
        result = data.get('Body', {}).get('stkCallback', {})

        if result.get('ResultCode') != 0:
            logger.warning(f"M-Pesa payment failed: {result}")
            return JsonResponse({"status": "failed"})

        # Extract payment details
        metadata = result.get('CallbackMetadata', {}).get('Item', [])

        amount = next((item['Value'] for item in metadata if item['Name'] == 'Amount'), None)
        phone = next((item['Value'] for item in metadata if item['Name'] == 'PhoneNumber'), None)
        mpesa_code = next((item['Value'] for item in metadata if item['Name'] == 'MpesaReceiptNumber'), None)

        if not phone:
            logger.error("Phone number not in callback")
            return JsonResponse({"status": "error"})

        phone = normalize_phone(phone)

        # Find customer
        customer = Customer.objects.filter(phone=phone).first()

        if not customer:
            logger.error(f"Customer not found: {phone}")
            return JsonResponse({"status": "error"})

        # Update payment
        payment = Payment.objects.filter(customer=customer, status="pending").first()
        if payment:
            payment.status = "completed"
            payment.mpesa_code = mpesa_code
            payment.completed_at = timezone.now()
            payment.save()

        logger.info(f"Payment completed: {phone} - {mpesa_code}")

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

# -------------------------
# GENERATE ACCOUNT
# -------------------------
def generate_account():
    return ''.join(random.choices(string.ascii_uppercase + string.digits, k=8))


# ===== PAYMENT PROCESSING =====

@csrf_exempt
@require_http_methods(["POST"])
def grant(request):
    """
    Initiate payment process
    Expected: phone_number, plan_id, router_id, account_number
    """
    try:
        data = json.loads(request.body.decode("utf-8"))

        phone = data.get("phone_number")
        plan_id = data.get("plan_id")
        router_id = data.get("router_id", 2)
        account_number = data.get("account_number")

        if not phone or not plan_id:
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
            customer = Customer.objects.create(
                phone=phone,
                username=username,
                password="1234",
                account_number=account_number or username,
                router_id=router_id,
            )

        # Get package and create payment
        try:
            package = Package.objects.get(id=plan_id)
        except Package.DoesNotExist:
            return JsonResponse({
                "status": "error",
                "message": "Invalid plan"
            }, status=400)

        # Create payment record
        payment = Payment.objects.create(
            customer=customer,
            amount=package.price,
            plan_id=plan_id,
            router_id=router_id,
            status="pending"
        )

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
        logger.error(f"Grant error: {e}")
        return JsonResponse({
            "status": "error",
            "message": str(e)
        }, status=500)


# -------------------------
# VERIFY PAYMENT (POLLING)
# -------------------------
@csrf_exempt
@require_http_methods(["POST"])
def verify(request):
    """
    Verify payment status (polling endpoint)
    Expected: account_number
    Returns: username, password if payment successful
    """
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

