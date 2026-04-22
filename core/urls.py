from django.urls import path
from .views import (mpesa_callback, hotspot_login,
                    authenticate_user, grant, verify,
                    voucher, mpesa_redeem
                    )

from django.http import HttpResponse
def test_view(request):
    return HttpResponse("OK")

urlpatterns = [
    path('mpesa/callback/', mpesa_callback, name='mpesa_callback'),
    path('login/', hotspot_login, name='hotspot_login'),
    path('auth/', authenticate_user, name='authenticate_user'),
    path("grant/", grant, name='grant'),
    path("verify/", verify, name='verify'),
    path("voucher/", voucher, name='voucher'),
    path("mpesa-redeem/", mpesa_redeem, name='mpesa_redeem'),
    path('test/', test_view)
]