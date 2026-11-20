import os
from unittest import mock

from cryptography.fernet import Fernet
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase

from core import crypto
from core.models import Router
from core.router_validators import validate_router_host
from tenants.models import Tenant

KEY1, KEY2 = Fernet.generate_key().decode(), Fernet.generate_key().decode()


class CryptoTests(TestCase):
    def test_round_trip_and_ciphertext_differs(self):
        with mock.patch.dict(os.environ, {"BA_ENCRYPTION_KEYS": KEY1}):
            token = crypto.encrypt_secret("s3cret-pass")
            self.assertNotIn("s3cret-pass", token)
            self.assertEqual(crypto.decrypt_secret(token), "s3cret-pass")

    def test_missing_key_is_an_error_not_plaintext(self):
        with mock.patch.dict(os.environ, {"BA_ENCRYPTION_KEYS": ""}):
            with self.assertRaises(ImproperlyConfigured):
                crypto.encrypt_secret("x")

    def test_wrong_key_cannot_decrypt(self):
        with mock.patch.dict(os.environ, {"BA_ENCRYPTION_KEYS": KEY1}):
            token = crypto.encrypt_secret("pw")
        with mock.patch.dict(os.environ, {"BA_ENCRYPTION_KEYS": KEY2}):
            with self.assertRaises(crypto.CryptoError):
                crypto.decrypt_secret(token)

    def test_key_rotation_old_tokens_still_decrypt(self):
        with mock.patch.dict(os.environ, {"BA_ENCRYPTION_KEYS": KEY1}):
            token = crypto.encrypt_secret("pw")
        with mock.patch.dict(os.environ, {"BA_ENCRYPTION_KEYS": f"{KEY2},{KEY1}"}):
            self.assertEqual(crypto.decrypt_secret(token), "pw")


class HostValidationTests(TestCase):
    def test_accepts_ip_and_hostname(self):
        for ok in ("10.10.10.2", "r1.example.com", "router-1", "2001:db8::1"):
            validate_router_host(ok)

    def test_rejects_urls_ports_and_junk(self):
        for bad in ("http://10.0.0.1", "10.0.0.1:8728", "a b", "", "host/path", "-bad.example.com", "x@y"):
            with self.assertRaises(ValidationError, msg=bad):
                validate_router_host(bad)


@mock.patch.dict(os.environ, {"BA_ENCRYPTION_KEYS": KEY1})
class RouterModelTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.a = Tenant.objects.create(name="A", slug="a", status="active")
        cls.b = Tenant.objects.create(name="B", slug="b", status="active")

    def make(self, tenant, name="R1", **kw):
        r = Router(tenant=tenant, name=name, host="10.0.0.1", username="api", **kw)
        r.set_password("topsecret")
        r.save()
        return r

    def test_password_stored_encrypted_and_never_in_repr(self):
        r = self.make(self.a)
        r.refresh_from_db()
        self.assertNotIn("topsecret", r.password_encrypted)
        self.assertEqual(r.get_password(), "topsecret")
        self.assertTrue(r.has_password)
        self.assertNotIn("topsecret", f"{r} {r!r} {r.__dict__}")

    def test_same_name_allowed_across_tenants_blocked_within(self):
        self.make(self.a, "Main"); self.make(self.b, "Main")
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.make(self.a, "Main")

    def test_legacy_id_unique_per_tenant_only(self):
        self.make(self.a, "R1", legacy_router_id=2); self.make(self.b, "R1", legacy_router_id=2)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.make(self.a, "R2", legacy_router_id=2)

    def test_one_default_router_per_tenant(self):
        self.make(self.a, "R1", is_default=True); self.make(self.b, "R1", is_default=True)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.make(self.a, "R2", is_default=True)
        self.make(self.a, "R3", is_default=False)
