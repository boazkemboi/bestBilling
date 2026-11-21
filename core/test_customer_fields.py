from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from core.models import Customer, Package, TenantCustomerField
from tenants.models import Tenant, TenantDomain, TenantMembership


HOST_A = "fields-a.example.com"
HOST_B = "fields-b.example.com"


@override_settings(ALLOWED_HOSTS=["*"], TENANT_MIDDLEWARE_ENABLED=True)
class TenantCustomerFieldTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.tenant_a = Tenant.objects.create(
            name="Fields Alpha",
            slug="fields-alpha",
            status="active",
        )
        cls.tenant_b = Tenant.objects.create(
            name="Fields Bravo",
            slug="fields-bravo",
            status="active",
        )
        TenantDomain.objects.create(
            tenant=cls.tenant_a,
            domain=HOST_A,
            is_primary=True,
            is_verified=True,
        )
        TenantDomain.objects.create(
            tenant=cls.tenant_b,
            domain=HOST_B,
            is_primary=True,
            is_verified=True,
        )
        cls.owner = User.objects.create_user("fields-owner", password="owner-password-123")
        TenantMembership.objects.create(
            tenant=cls.tenant_a,
            user=cls.owner,
            role="owner",
        )
        cls.package = Package.objects.create(
            tenant=cls.tenant_a,
            name="Alpha Hotspot",
            price=100,
            duration=timedelta(days=30),
        )

    def setUp(self):
        self.client.force_login(self.owner)

    def customer_payload(self, username="fielduser", **extra):
        payload = {
            "name": "Field Test Customer",
            "phone": "0711000100",
            "username": username,
            "password": "secure1234",
            "account_number": "",
            "service_type": "hotspot",
            "package": str(self.package.pk),
            "mac_address": "",
            "ip_address": "",
            "router_id": "2",
            "pppoe_username": "",
            "pppoe_password": "",
        }
        payload.update(extra)
        return payload

    def test_field_definitions_are_tenant_scoped_and_choice_values_persist(self):
        create = self.client.post(
            "/app/customer-fields/",
            {
                "label": "Installation Area",
                "field_type": "choice",
                "choice_options": "North\nSouth",
                "is_required": "on",
                "position": 1,
            },
            HTTP_HOST=HOST_A,
        )
        self.assertEqual(create.status_code, 302)
        field = TenantCustomerField.objects.get(tenant=self.tenant_a)

        missing = self.client.post(
            "/app/customers/new/",
            self.customer_payload(username="missing-area"),
            HTTP_HOST=HOST_A,
        )
        self.assertEqual(missing.status_code, 200)
        self.assertFalse(Customer.objects.filter(username="missing-area").exists())

        saved = self.client.post(
            "/app/customers/new/",
            self.customer_payload(
                username="saved-area",
                **{field.slug: "North"},
            ),
            HTTP_HOST=HOST_A,
        )
        self.assertEqual(saved.status_code, 302)
        customer = Customer.objects.get(tenant=self.tenant_a, username="saved-area")
        self.assertEqual(customer.custom_fields, {field.slug: "North"})

        detail = self.client.get(
            f"/app/customers/{customer.pk}/",
            HTTP_HOST=HOST_A,
        )
        self.assertContains(detail, "Installation Area")
        self.assertContains(detail, "North")

    def test_custom_field_cannot_be_toggled_across_tenants(self):
        foreign = TenantCustomerField.objects.create(
            tenant=self.tenant_b,
            label="Building",
            slug="building",
            field_type="text",
        )

        response = self.client.post(
            f"/app/customer-fields/{foreign.pk}/toggle/",
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 404)
        foreign.refresh_from_db()
        self.assertTrue(foreign.is_active)

    def test_customer_edit_updates_existing_custom_field_value(self):
        field = TenantCustomerField.objects.create(
            tenant=self.tenant_a,
            label="Building",
            slug="building",
            field_type="text",
        )
        customer = Customer.objects.create(
            tenant=self.tenant_a,
            name="Existing Customer",
            phone="0711000200",
            username="existing-field-customer",
            password="secure1234",
            custom_fields={field.slug: "Old value"},
        )

        response = self.client.post(
            f"/app/customers/{customer.pk}/edit/",
            {
                "name": customer.name,
                "phone": customer.phone,
                "messaging_consent": "",
                "username": customer.username,
                "account_number": "",
                "service_type": "hotspot",
                "package": "",
                "mac_address": "",
                "ip_address": "",
                "mikrotik_router": "",
                "pppoe_username": "",
                "password": "",
                "pppoe_password": "",
                field.slug: "New value",
            },
            HTTP_HOST=HOST_A,
        )

        self.assertEqual(response.status_code, 302)
        customer.refresh_from_db()
        self.assertEqual(customer.custom_fields, {field.slug: "New value"})
