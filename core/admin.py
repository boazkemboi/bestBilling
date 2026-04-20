from django.contrib import admin
from .models import Customer, Package, Payment

admin.site.register(Customer)
admin.site.register(Package)
admin.site.register(Payment)