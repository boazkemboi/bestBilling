from django.urls import path
from .views import (mpesa_callback, hotspot_login,
                    authenticate_user, grant, verify,
                    redeem_voucher, redeem_mpesa_code,
                    deactivate_expired #mpesa_redeem
                    )

app_name = 'core'

from django.http import HttpResponse
def test_view(request):
    return HttpResponse("OK")

urlpatterns = [
    path('mpesa/callback/', mpesa_callback, name='mpesa_callback'),
    path('hotspot/login/', hotspot_login, name='hotspot_login'),
    path('authenticate/', authenticate_user, name='authenticate_user'),
    path("grant/", grant, name='grant'),
    path("verify/", verify, name='verify'),
    path("redeem-voucher/", redeem_voucher, name='redeem_voucher'),

    #path("mpesa-redeem/", mpesa_redeem, name='mpesa_redeem'),
    path('redeem_mpesa_code/', redeem_mpesa_code, name='redeem_mpesa'),
    path('deactivate-expired/', deactivate_expired, name='deactivate_expired'),
    path('test/', test_view)
]