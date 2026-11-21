from django.urls import path
#from .mikrotik import test_mikrotik_connection
from .views import (mpesa_callback, hotspot_login,
                    authenticate_user, grant, verify,
                    redeem_mpesa_code,
                    deactivate_expired, pppoe_purchase, account_lookup

                    )
from .views_vouchers import redeem_voucher_api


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
    path("redeem-voucher/", redeem_voucher_api, name='redeem_voucher'),

    #path("mpesa-redeem/", mpesa_redeem, name='mpesa_redeem'),
    path('redeem_mpesa_code/', redeem_mpesa_code, name='redeem_mpesa'),
    path('deactivate-expired/', deactivate_expired, name='deactivate_expired'),
    path('test/', test_view),
    path("pppoe/", pppoe_purchase, name="pppoe_purchase"),
    path("account-lookup/", account_lookup, name="account_lookup"),
    #path('check-mikrotik-ssh/', mikrotik_status_via_ssh, name='mikrotik_status_via_sshexit'),
    #path('mikrotik-ssh/', mikrotik_dashboard_ssh, name='mikrotik_dashboard_ssh'),
    #path('test-mikrotik/', test_mikrotik_connection, name='test_mikrotik'),
]
