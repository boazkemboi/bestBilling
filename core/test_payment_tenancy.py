import json
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone

from core.models import Customer, Package, Payment
from tenants.models import Tenant, TenantDomain


HOST_A = "isp-a.example.com"
HOST_B = "isp-b.example.com"


@override_settings(
    ALLOWED_HOSTS=["*"],
    TENANT_MIDDLEWARE_ENABLED=True,
    MPESA_ALLOW_SHARED_CREDENTIALS=True,
)
class PaymentTenancyTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.a = Tenant.objects.create(
            name="Alpha ISP",
            slug="alpha",
            status="active",
        )
        cls.b = Tenant.objects.create(
            name="Bravo ISP",
            slug="bravo",
            status="active",
        )

        TenantDomain.objects.create(
            tenant=cls.a,
            domain=HOST_A,
            is_primary=True,
            is_verified=True,
        )
        TenantDomain.objects.create(
            tenant=cls.b,
            domain=HOST_B,
            is_primary=True,
            is_verified=True,
        )

        cls.package_a = Package.objects.create(
            tenant=cls.a,
            name="Alpha Hotspot",
            price=100,
            duration=timedelta(days=30),
            code="ALPHA",
            service_type="hotspot",
        )
        cls.package_b = Package.objects.create(
            tenant=cls.b,
            name="Bravo Hotspot",
            price=200,
            duration=timedelta(days=30),
            code="BRAVO",
            service_type="hotspot",
        )
        cls.pppoe_a = Package.objects.create(
            tenant=cls.a,
            name="Alpha PPPoE",
            price=500,
            duration=timedelta(days=30),
            code="ALPHA-PPPOE",
            service_type="pppoe",
        )

        cls.customer_a = Customer.objects.create(
            tenant=cls.a,
            name="Alpha Subscriber",
            phone="0711000001",
            username="alphauser",
            account_number="ALPHA001",
            service_type="hotspot",
        )
        cls.customer_b = Customer.objects.create(
            tenant=cls.b,
            name="Bravo Subscriber",
            phone="0722000002",
            username="bravouser",
            account_number="BRAVO001",
            service_type="hotspot",
        )
        cls.pppoe_b = Customer.objects.create(
            tenant=cls.b,
            name="Bravo PPPoE Subscriber",
            phone="0722000003",
            username="bravopppoe",
            account_number="BRAVOPPP",
            service_type="pppoe",
            pppoe_username="bravopppoe",
            pppoe_password="bravopass",
        )

    def grant(self, payload, host=HOST_A):
        return self.client.post(
            "/api/grant/",
            data=json.dumps(payload),
            content_type="application/json",
            HTTP_HOST=host,
        )

    def verify(self, payload, host=HOST_A):
        return self.client.post(
            "/api/verify/",
            data=json.dumps(payload),
            content_type="application/json",
            HTTP_HOST=host,
        )

    def callback(self, checkout_id, result_code=0, receipt="TEST12345"):
        items = []
        if receipt:
            items.append({
                "Name": "MpesaReceiptNumber",
                "Value": receipt,
            })

        return self.client.post(
            "/api/mpesa/callback/",
            data=json.dumps({
                "Body": {
                    "stkCallback": {
                        "ResultCode": result_code,
                        "CheckoutRequestID": checkout_id,
                        "CallbackMetadata": {"Item": items},
                    }
                }
            }),
            content_type="application/json",
            HTTP_HOST="callback.example.com",
        )

    def create_payment(
        self,
        *,
        tenant=None,
        customer=None,
        package=None,
        checkout_id="CHECKOUT-001",
        status="pending",
        receipt=None,
    ):
        tenant = tenant or self.a
        customer = customer or self.customer_a
        package = package or self.package_a

        return Payment.objects.create(
            tenant=tenant,
            customer=customer,
            package=package,
            amount=package.price,
            checkout_request_id=checkout_id,
            mpesa_code=receipt,
            status=status,
        )

    # ---------------------------------------------------------
    # Checkout tenant isolation
    # ---------------------------------------------------------

    @patch("core.views.stk_push")
    def test_tenant_cannot_purchase_other_tenant_package_by_id(self, stk):
        response = self.grant({
            "phone_number": "0711000001",
            "plan_id": self.package_b.pk,
        })

        self.assertEqual(response.status_code, 400)
        stk.assert_not_called()

    @patch("core.views.stk_push")
    def test_tenant_cannot_purchase_other_tenant_package_by_code(self, stk):
        response = self.grant({
            "phone_number": "0711000001",
            "plan_id": "BRAVO",
        })

        self.assertEqual(response.status_code, 400)
        stk.assert_not_called()

    @patch("core.views.stk_push")
    def test_tenant_cannot_resolve_other_tenant_pppoe_account(self, stk):
        response = self.grant({
            "phone_number": "0711000009",
            "plan_id": self.pppoe_a.pk,
            "account_number": "BRAVOPPP",
        })

        self.assertEqual(response.status_code, 404)
        stk.assert_not_called()

    @patch("core.views.stk_push")
    def test_tenant_cannot_resolve_other_tenant_pppoe_phone(self, stk):
        response = self.grant({
            "phone_number": "0722000003",
            "plan_id": self.pppoe_a.pk,
        })

        self.assertEqual(response.status_code, 404)
        stk.assert_not_called()

    @patch("core.views.stk_push", return_value={
        "CheckoutRequestID": "ALPHA-CHECKOUT-001",
    })
    def test_hotspot_checkout_does_not_reuse_other_tenant_customer(self, stk):
        response = self.grant({
            "phone_number": "0722000002",
            "plan_id": self.package_a.pk,
        })

        self.assertEqual(response.status_code, 200)

        new_customer = Customer.objects.get(
            tenant=self.a,
            phone="254722000002",
        )
        self.assertNotEqual(new_customer.pk, self.customer_b.pk)
        self.assertEqual(new_customer.tenant_id, self.a.pk)

    @patch("core.views.stk_push", return_value={
        "CheckoutRequestID": "ALPHA-CHECKOUT-002",
    })
    def test_new_hotspot_customer_and_payment_belong_to_current_tenant(self, stk):
        response = self.grant({
            "phone_number": "0711000099",
            "plan_id": self.package_a.pk,
        })

        self.assertEqual(response.status_code, 200)
        data = response.json()

        customer = Customer.objects.get(
            tenant=self.a,
            phone="254711000099",
        )
        payment = Payment.objects.get(
            checkout_request_id="ALPHA-CHECKOUT-002",
        )

        self.assertEqual(customer.tenant_id, self.a.pk)
        self.assertEqual(payment.tenant_id, self.a.pk)
        self.assertEqual(payment.customer_id, customer.pk)
        self.assertEqual(payment.package_id, self.package_a.pk)
        self.assertEqual(data["account_number"], customer.account_number)

    @patch("core.views.stk_push")
    def test_unknown_host_cannot_initiate_checkout(self, stk):
        response = self.grant({
            "phone_number": "0711000001",
            "plan_id": self.package_a.pk,
        }, host="unknown.example.com")

        self.assertEqual(response.status_code, 404)
        stk.assert_not_called()

    @patch("core.views.stk_push")
    def test_suspended_tenant_cannot_initiate_checkout(self, stk):
        self.a.status = "suspended"
        self.a.save(update_fields=["status"])

        response = self.grant({
            "phone_number": "0711000001",
            "plan_id": self.package_a.pk,
        })

        self.assertEqual(response.status_code, 404)
        stk.assert_not_called()

        self.a.status = "active"
        self.a.save(update_fields=["status"])

    @patch("core.views.stk_push")
    def test_daraja_arguments_and_checkout_response_contract(self, stk):
        stk.return_value = {
            "CheckoutRequestID": "ALPHA-DARAJA-001",
        }

        response = self.grant({
            "phone_number": "0711000001",
            "plan_id": self.package_a.pk,
        })

        self.assertEqual(response.status_code, 200)
        data = response.json()

        created_customer = Customer.objects.get(
            tenant=self.a,
            phone="254711000001",
        )

        stk.assert_called_once_with(
            "254711000001",
            self.package_a.price,
            created_customer.account_number,
        )
        self.assertEqual(data["status"], "success")
        self.assertEqual(
            data["checkout_request_id"],
            "ALPHA-DARAJA-001",
        )
        self.assertEqual(
            data["account_number"],
            created_customer.account_number,
        )
        self.assertNotIn("username", data)
        self.assertNotIn("service_type", data)

        payment = Payment.objects.get(
            checkout_request_id="ALPHA-DARAJA-001",
        )
        self.assertEqual(payment.tenant_id, self.a.pk)

    def test_hotspot_authentication_is_scoped_to_the_request_tenant(self):
        Customer.objects.create(
            tenant=self.a,
            phone="0711000010",
            username="shared-hotspot-name",
            password="alpha-secret",
            is_active=False,
        )
        Customer.objects.create(
            tenant=self.b,
            phone="0722000010",
            username="shared-hotspot-name",
            password="bravo-secret",
            is_active=True,
        )

        response = self.client.get(
            "/api/authenticate/?username=shared-hotspot-name",
            HTTP_HOST=HOST_A,
        )
        response_b = self.client.get(
            "/api/authenticate/?username=shared-hotspot-name",
            HTTP_HOST=HOST_B,
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"DENY")
        self.assertEqual(response_b.content, b"ALLOW")

    @patch("core.views.stk_push")
    def test_new_public_hotspot_account_does_not_use_a_default_password(self, stk):
        stk.return_value = {"CheckoutRequestID": "RANDOM-CREDENTIALS"}

        response = self.grant({
            "phone_number": "0711000011",
            "plan_id": self.package_a.pk,
        })

        self.assertEqual(response.status_code, 200)
        customer = Customer.objects.get(tenant=self.a, phone="254711000011")
        self.assertNotEqual(customer.password, "1234")
        self.assertGreaterEqual(len(customer.password), 12)

    # ---------------------------------------------------------
    # Verification isolation and exact checkout matching
    # ---------------------------------------------------------

    def test_tenant_cannot_verify_other_tenant_customer_payment(self):
        payment = self.create_payment(
            tenant=self.b,
            customer=self.customer_b,
            package=self.package_b,
            checkout_id="BRAVO-VERIFY-001",
        )

        response = self.verify({
            "account_number": self.customer_b.account_number,
            "checkout_request_id": payment.checkout_request_id,
        })

        self.assertEqual(response.status_code, 404)

    def test_missing_checkout_id_cannot_use_old_completed_payment(self):
        self.create_payment(
            customer=self.customer_a,
            package=self.package_a,
            checkout_id="OLD-COMPLETED",
            status="completed",
            receipt="OLD123",
        )

        response = self.verify({
            "account_number": self.customer_a.account_number,
        })

        self.assertEqual(response.status_code, 400)

    def test_exact_checkout_id_returns_pending_status(self):
        payment = self.create_payment(
            checkout_id="VERIFY-PENDING",
            status="pending",
        )

        response = self.verify({
            "account_number": self.customer_a.account_number,
            "checkout_request_id": payment.checkout_request_id,
        })

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["Status"], "pending")

    def test_exact_checkout_id_confirms_payment_without_disclosing_credentials(self):
        self.customer_a.package = self.package_a
        self.customer_a.is_active = True
        self.customer_a.save(update_fields=["package", "is_active"])

        payment = self.create_payment(
            checkout_id="VERIFY-COMPLETED",
            status="completed",
            receipt="DONE123",
        )

        response = self.verify({
            "account_number": self.customer_a.account_number,
            "checkout_request_id": payment.checkout_request_id,
        })

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["Status"], "success")
        self.assertNotIn("username", response.json())
        self.assertNotIn("tyhK", response.json())
        self.assertIn("Message", response.json())

    def test_exact_checkout_id_returns_failed_status(self):
        payment = self.create_payment(
            checkout_id="VERIFY-FAILED",
            status="failed",
        )

        response = self.verify({
            "account_number": self.customer_a.account_number,
            "checkout_request_id": payment.checkout_request_id,
        })

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["Status"], "danger")

    # ---------------------------------------------------------
    # Receipt redemption isolation
    # ---------------------------------------------------------

    @patch("core.views.sync_customer_to_router")
    def test_tenant_cannot_redeem_other_tenant_receipt(self, sync):
        self.create_payment(
            tenant=self.b,
            customer=self.customer_b,
            package=self.package_b,
            checkout_id="BRAVO-RECEIPT-001",
            status="completed",
            receipt="BRAVORECEIPT",
        )

        response = self.client.post(
            "/api/redeem_mpesa_code/",
            data=json.dumps({"mpesa_code": "BRAVORECEIPT"}),
            content_type="application/json",
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 404)
        sync.assert_not_called()

    @patch("core.views.sync_customer_to_router", return_value=True)
    def test_mpesa_receipt_redemption_does_not_disclose_credentials(self, sync):
        self.customer_a.package = self.package_a
        self.customer_a.is_active = True
        self.customer_a.save(update_fields=["package", "is_active"])
        self.create_payment(
            customer=self.customer_a,
            package=self.package_a,
            checkout_id="ALPHA-RECEIPT-001",
            status="completed",
            receipt="ALPHARECEIPT",
        )

        response = self.client.post(
            "/api/redeem_mpesa_code/",
            data=json.dumps({"mpesa_code": "ALPHARECEIPT"}),
            content_type="application/json",
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "success")
        self.assertNotIn("username", response.json())
        self.assertNotIn("tyhK", response.json())
        sync.assert_called_once_with(self.customer_a)

    # ---------------------------------------------------------
    # Callback validation and idempotency
    # ---------------------------------------------------------

    @patch("core.views.activate_customer")
    def test_callback_rejects_payment_customer_tenant_mismatch(self, activate):
        payment = self.create_payment(
            tenant=self.a,
            customer=self.customer_b,
            package=self.package_a,
            checkout_id="MISMATCH-CUSTOMER",
        )

        response = self.callback(payment.checkout_request_id)

        self.assertEqual(response.status_code, 200)
        payment.refresh_from_db()
        self.assertEqual(payment.status, "pending")
        activate.assert_not_called()

    @patch("core.views.activate_customer")
    def test_callback_rejects_package_from_another_tenant(self, activate):
        payment = self.create_payment(
            tenant=self.a,
            customer=self.customer_a,
            package=self.package_b,
            checkout_id="MISMATCH-PACKAGE",
        )

        response = self.callback(payment.checkout_request_id)

        self.assertEqual(response.status_code, 200)
        payment.refresh_from_db()
        self.assertEqual(payment.status, "pending")
        activate.assert_not_called()

    @patch("core.views.sync_customer_to_router", return_value=True)
    @patch("core.views.activate_customer")
    def test_successful_callback_activates_exactly_once(
        self,
        activate,
        sync,
    ):
        payment = self.create_payment(
            checkout_id="SUCCESS-ONCE",
        )
        activate.return_value = self.customer_a

        first = self.callback(payment.checkout_request_id)
        second = self.callback(payment.checkout_request_id)

        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)

        payment.refresh_from_db()
        self.assertEqual(payment.status, "completed")
        self.assertEqual(payment.mpesa_code, "TEST12345")
        activate.assert_called_once_with(
            self.customer_a,
            self.package_a,
        )
        sync.assert_called_once_with(self.customer_a)

    @patch("core.views.activate_customer")
    def test_failed_callback_never_activates_subscriber(self, activate):
        payment = self.create_payment(
            checkout_id="FAILED-CALLBACK",
        )

        response = self.callback(
            payment.checkout_request_id,
            result_code=1032,
            receipt=None,
        )

        self.assertEqual(response.status_code, 200)
        payment.refresh_from_db()
        self.assertEqual(payment.status, "failed")
        activate.assert_not_called()

    @patch("core.views.activate_customer")
    def test_successful_callback_without_receipt_never_activates(self, activate):
        payment = self.create_payment(
            checkout_id="NO-RECEIPT",
        )

        response = self.callback(
            payment.checkout_request_id,
            result_code=0,
            receipt=None,
        )

        self.assertEqual(response.status_code, 200)
        payment.refresh_from_db()
        self.assertEqual(payment.status, "pending")
        activate.assert_not_called()

    @patch("core.views.activate_customer")
    def test_duplicate_checkout_id_across_statuses_is_rejected(self, activate):
        pending = self.create_payment(
            checkout_id="DUPLICATE-CHECKOUT",
            status="pending",
        )
        self.create_payment(
            tenant=self.a,
            customer=self.customer_a,
            package=self.package_a,
            checkout_id="DUPLICATE-CHECKOUT",
            status="completed",
            receipt="ALREADYDONE",
        )

        response = self.callback(pending.checkout_request_id)

        self.assertEqual(response.status_code, 200)
        pending.refresh_from_db()
        self.assertEqual(pending.status, "pending")
        activate.assert_not_called()

    @patch("core.views.activate_customer")
    def test_callback_for_already_completed_payment_does_not_reactivate(
        self,
        activate,
    ):
        payment = self.create_payment(
            checkout_id="ALREADY-COMPLETED",
            status="completed",
            receipt="EXISTING123",
        )

        response = self.callback(payment.checkout_request_id)

        self.assertEqual(response.status_code, 200)
        activate.assert_not_called()


    # ---------------------------------------------------------
    # Public subscription portal account lookup
    # ---------------------------------------------------------

    def test_account_lookup_returns_name_without_sensitive_details(self):
        response = self.client.post(
            "/api/account-lookup/",
            data=json.dumps({
                "account_number": "ALPHA001",
                "service_type": "hotspot",
            }),
            content_type="application/json",
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 200)
        data = response.json()

        self.assertEqual(data["status"], "success")
        self.assertEqual(data["customer_name"], "Alpha Subscriber")
        self.assertNotIn("phone", data)
        self.assertNotIn("password", data)
        self.assertNotIn("username", data)

    def test_account_lookup_rejects_another_tenants_account(self):
        response = self.client.post(
            "/api/account-lookup/",
            data=json.dumps({
                "account_number": "BRAVO001",
                "service_type": "hotspot",
            }),
            content_type="application/json",
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 404)
        self.assertNotIn("Bravo Subscriber", response.content.decode())

    def test_account_lookup_rejects_wrong_service_type(self):
        response = self.client.post(
            "/api/account-lookup/",
            data=json.dumps({
                "account_number": "ALPHA001",
                "service_type": "pppoe",
            }),
            content_type="application/json",
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 404)

    def test_account_lookup_supports_pppoe_accounts(self):
        response = self.client.post(
            "/api/account-lookup/",
            data=json.dumps({
                "account_number": "BRAVOPPP",
                "service_type": "pppoe",
            }),
            content_type="application/json",
            HTTP_HOST=HOST_B,
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()["customer_name"],
            "Bravo PPPoE Subscriber",
        )

    # ---------------------------------------------------------
    # Public portal checkout account validation
    # ---------------------------------------------------------

    @patch("core.views.stk_push")
    def test_invalid_account_cannot_fall_back_to_matching_phone(self, stk):
        response = self.grant({
            "phone_number": "0711000001",
            "plan_id": self.package_a.pk,
            "account_number": "INVALID001",
        })

        self.assertEqual(response.status_code, 404)
        stk.assert_not_called()

        self.assertFalse(
            Payment.objects.filter(
                tenant=self.a,
                customer=self.customer_a,
            ).exists()
        )

    @patch("core.views.stk_push")
    def test_checkout_rejects_account_with_wrong_service_type(self, stk):
        response = self.grant({
            "phone_number": "0711000001",
            "plan_id": self.pppoe_a.pk,
            "account_number": "ALPHA001",
        })

        self.assertEqual(response.status_code, 404)
        stk.assert_not_called()

    @patch("core.views.stk_push")
    def test_existing_account_checkout_uses_tenant_customer_and_package(self, stk):
        stk.return_value = {
            "CheckoutRequestID": "PORTAL-ALPHA-001",
        }

        response = self.grant({
            "phone_number": "0722333444",
            "plan_id": self.package_a.pk,
            "account_number": "ALPHA001",
        })

        self.assertEqual(response.status_code, 200)
        data = response.json()

        self.assertEqual(data["status"], "success")
        self.assertEqual(data["account_number"], "ALPHA001")
        self.assertNotIn("username", data)
        self.assertNotIn("service_type", data)

        stk.assert_called_once_with(
            "254722333444",
            self.package_a.price,
            "ALPHA001",
        )

        payment = Payment.objects.get(
            checkout_request_id="PORTAL-ALPHA-001",
        )

        self.assertEqual(payment.tenant_id, self.a.pk)
        self.assertEqual(payment.customer_id, self.customer_a.pk)
        self.assertEqual(payment.package_id, self.package_a.pk)
        self.assertEqual(payment.amount, self.package_a.price)
