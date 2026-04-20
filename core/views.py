from django.shortcuts import render
from django.http import JsonResponse, HttpResponseRedirect
from .models import Customer, Payment
from .mikrotik import enable_user
from datetime import timedelta
from django.utils import timezone
import json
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
