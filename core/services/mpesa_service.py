from ..mpesa import stk_push

def initiate_payment(customer, amount):
    return stk_push(customer.phone, amount)