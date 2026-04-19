from django.shortcuts import render
from django.http import JsonResponse
from .models import Customer, Payment
from .mikrotik import enable_user
from datetime import timedelta
from django.utils import timezone
import json
from .mikrotik import disable_user

def mpesa_callback(request):
    data = json.loads(request.body)

    try:
        result = data['Body']['stkCallback']
        if result['ResultCode'] == 0:
            metadata = result['CallbackMetadata']['Item']

            amount = next(i['Value'] for i in metadata if i['Name'] == 'Amount')
            phone = next(i['Value'] for i in metadata if i['Name'] == 'PhoneNumber')
            code = next(i['Value'] for i in metadata if i['Name'] == 'MpesaReceiptNumber')

            customer = Customer.objects.get(phone=phone)

            Payment.objects.create(
                customer=customer,
                amount=amount,
                mpesa_code=code,
                status="completed"
            )

            # Activate internet
            customer.is_active = True
            customer.expiry_date = timezone.now() + timedelta(days=customer.package.duration_days)
            customer.save()

            enable_user(customer.username)

    except Exception as e:
        print(e)

    return JsonResponse({"ResultCode": 0, "ResultDesc": "Accepted"})

def deactivate_expired_users():
    users = Customer.objects.filter(is_active=True, expiry_date__lt=timezone.now())

    for user in users:
        user.is_active = False
        user.save()
        disable_user(user.username)
