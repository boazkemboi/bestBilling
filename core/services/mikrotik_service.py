from ..mikrotik import enable_user, disable_user

def activate_customer(customer):
    enable_user(customer.username)
    customer.is_active = True
    customer.save()


def deactivate_customer(customer):
    disable_user(customer.username)
    customer.is_active = False
    customer.save()