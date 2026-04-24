import requests
from requests.auth import HTTPBasicAuth
from django.conf import settings
import base64
from datetime import datetime
import logging

logger = logging.getLogger(__name__)

CONSUMER_KEY = settings.CONSUMER_KEY
CONSUMER_SECRET = settings.CONSUMER_SECRET

def get_access_token():
    url = "https://api.safaricom.co.ke/oauth/v1/generate?grant_type=client_credentials"

    try:
        response = requests.get(
            url,
            auth=HTTPBasicAuth(
                settings.CONSUMER_KEY,
                settings.CONSUMER_SECRET
            )
        )

        data = response.json()
        return data.get("access_token")

    except Exception as e:
        logger.error(f"MPESA TOKEN ERROR: {e}")
        return None

def stk_push(phone, amount, account_reference="ISP"):
    access_token = get_access_token()

    if not access_token:
        return {"error": "No access token"}

    url = "https://api.safaricom.co.ke/mpesa/stkpush/v1/processrequest"

    timestamp = datetime.now().strftime('%Y%m%d%H%M%S')

    password = base64.b64encode(
        f"{settings.MPESA_SHORTCODE}{settings.MPESA_PASSKEY}{timestamp}".encode()
    ).decode()

    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json"
    }

    payload = {
        "BusinessShortCode": settings.MPESA_SHORTCODE,
        "Password": password,
        "Timestamp": timestamp,
        "TransactionType": "CustomerPayBillOnline",
        "Amount": int(amount),
        "PartyA": phone,
        "PartyB": settings.MPESA_SHORTCODE,
        "PhoneNumber": phone,
        "CallBackURL": settings.MPESA_CALLBACK_URL,
        "AccountReference": account_reference,
        "TransactionDesc": "Internet Payment"
    }

    try:
        response = requests.post(url, json=payload, headers=headers)
        data = response.json()

        logger.error(f"STK RESPONSE: {data}")

        return data

    except Exception as e:
        logger.error(f"STK PUSH ERROR: {e}")
        return {"error": str(e)}

