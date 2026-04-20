from django.urls import path
from .views import mpesa_callback, hotspot_login, authenticate_user

urlpatterns = [
    path('mpesa/callback/', mpesa_callback, name='mpesa_callback'),
    path('login/', hotspot_login, name='hotspot_login'),
    path('auth/', authenticate_user, name='authenticate_user')
]