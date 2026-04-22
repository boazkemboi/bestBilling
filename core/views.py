from django.shortcuts import render
from django.http import JsonResponse, HttpResponseRedirect
from .models import Customer, Payment
from .mikrotik import enable_user, create_user
from datetime import timedelta
from django.utils import timezone
import json, random, string
from .mikrotik import disable_user
from django.http import HttpResponse
from django.views.decorators.csrf import csrf_exempt

def home(request):
    return HttpResponse("ISP Billing System is Running 🚀")

def get_customer_by_phone(phone):
    phone = str(phone).replace("+254", "0")
    return Customer.objects.filter(phone=phone).first()

def normalize(phone):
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

@csrf_exempt
def mpesa_callback(request):

    print("🔥 CALLBACK HIT")

    try:
        data = json.loads(request.body)
        print("📦 RAW DATA:", data)

        result = data['Body']['stkCallback']

        if result['ResultCode'] != 0:
            print("❌ Payment failed")
            return JsonResponse({"status": "failed"})

        metadata = result['CallbackMetadata']['Item']

        amount = get_item(metadata, "Amount")
        phone = get_item(metadata, "PhoneNumber")
        code = get_item(metadata, "MpesaReceiptNumber")

        phone = normalize(phone)

        if not phone:
            print("❌ PHONE NOT FOUND IN CALLBACK")
            return JsonResponse({"error": "Invalid callback"})

        print("📞 PHONE:", phone)

        # 🔍 FIX MOST COMMON ISSUE HERE
        phone = normalize(phone)
        customer = Customer.objects.filter(phone=str(phone)).first()

        if not customer:
            print("❌ CUSTOMER NOT FOUND")
            return JsonResponse({"error": "Customer not found"})

        print("✅ CUSTOMER FOUND:", customer)

        # 💰 Save payment
        Payment.objects.create(
            customer=customer,
            amount=amount,
            mpesa_code=code,
            status="completed"
        )

        print("💰 PAYMENT SAVED")

        # 🔓 Activate customer
        customer.is_active = True
        customer.expiry_date = timezone.now() + timedelta(days=customer.package.duration_days)
        customer.save()

        print("✅ CUSTOMER ACTIVATED")

        # 🌐 MikroTik enable
        try:
            enable_user(customer.username)
            print("📶 MIKROTIK ENABLED")
        except Exception as e:
            print("❌ MIKROTIK ERROR:", e)

        return JsonResponse({"status": "success"})

    except Exception as e:
        print("💥 ERROR:", e)
        return JsonResponse({"error": str(e)})

def deactivate_expired_users():
    users = Customer.objects.filter(is_active=True, expiry_date__lt=timezone.now())

    for user in users:
        user.is_active = False
        user.save()
        disable_user(user.username)

def hotspot_login(request):
    return render(request, "login.html", {
        "username": request.GET.get("username", ""),
        "password": request.GET.get("password", ""),
        "link_login": request.GET.get("link-login", ""),
    })

def authenticate_user(request):
    username = (
        request.GET.get("username") or
        request.POST.get("username") or
        request.GET.get("user")
    )

    link_login = request.GET.get("link-login") or request.POST.get("link_login")

    if not username:
        return HttpResponse("DENY: No username provided")

    customer = Customer.objects.filter(username=username).first()

    # ❌ Invalid user
    if not customer:
        if link_login:
            return HttpResponseRedirect(f"{link_login}?error=invalid")
        return HttpResponse("DENY: Invalid user")

    # ❌ Inactive user
    if not customer.is_active:
        if link_login:
            return HttpResponseRedirect(f"{link_login}?error=inactive")
        return HttpResponse("DENY: Account inactive")

    # ✅ SUCCESS → allow MikroTik login
    if link_login:
        return HttpResponseRedirect(link_login)

    return HttpResponse("ALLOW")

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


# -------------------------
# GRANT (START PAYMENT)
# -------------------------

@csrf_exempt
def grant(request):

    # 🔴 MUST ensure body exists and is valid JSON
    try:
        if not request.body:
            return JsonResponse({
                "status": "error",
                "message": "Empty request body"
            }, status=400)

        data = json.loads(request.body.decode("utf-8"))

    except json.JSONDecodeError:
        return JsonResponse({
            "status": "error",
            "message": "Invalid JSON format"
        }, status=400)

    except Exception as e:
        return JsonResponse({
            "status": "error",
            "message": str(e)
        }, status=500)

    # 🔵 validate required fields safely
    phone = data.get("phone_number")
    plan_id = data.get("plan_id")
    amount = data.get("amount")

    if not phone or not plan_id:
        return JsonResponse({
            "status": "error",
            "message": "Missing required fields"
        }, status=400)

    # 🔵 generate account safely
    account_number = generate_account()
    username = account_number
    password = "1234"

    # 🔵 create customer
    customer = Customer.objects.create(
        phone=phone,
        username=username,
        password=password,
        account_number=account_number
    )

    return JsonResponse({
        "status": "success",
        "account_number": account_number
    })


# -------------------------
# VERIFY PAYMENT (POLLING)
# -------------------------
@csrf_exempt
def verify(request):
    data = json.loads(request.body)

    account = data["account_number"]

    try:
        customer = Customer.objects.get(account_number=account)

        # SIMULATED PAYMENT APPROVAL
        if not customer.is_active:
            customer.is_active = True
            customer.save()

            create_user(customer.username, customer.password)
            enable_user(customer.username)

        return JsonResponse({
            "status": "success",
            "username": customer.username,
            "password": customer.password
        })

    except Customer.DoesNotExist:
        return JsonResponse({"status": "error"})


# -------------------------
# VOUCHER (SIMPLE LOGIC)
# -------------------------
@csrf_exempt
def voucher(request):
    data = json.loads(request.body)

    code = data["voucher_code"]

    if code == "FREE123":

        username = generate_account()

        Customer.objects.create(
            phone="voucher",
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

    return JsonResponse({"status": "error"})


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

