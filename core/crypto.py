"""Secret encryption for stored router credentials (Fernet, rotatable keys)."""
import os

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.core.exceptions import ImproperlyConfigured


class CryptoError(Exception):
    """A stored secret could not be decrypted. Never includes secret material."""


def _fernet():
    raw = os.environ.get("BA_ENCRYPTION_KEYS", "")
    keys = [k.strip() for k in raw.split(",") if k.strip()]
    if not keys:
        raise ImproperlyConfigured("BA_ENCRYPTION_KEYS is not set.")
    try:
        # First key encrypts; all keys can decrypt, so keys can be rotated.
        return MultiFernet([Fernet(k.encode()) for k in keys])
    except (ValueError, TypeError):
        raise ImproperlyConfigured("BA_ENCRYPTION_KEYS contains an invalid key.") from None


def encrypt_secret(plain):
    return _fernet().encrypt(plain.encode("utf-8")).decode("ascii")


def decrypt_secret(token):
    if not token:
        return ""
    try:
        return _fernet().decrypt(token.encode("ascii")).decode("utf-8")
    except InvalidToken:
        raise CryptoError("Stored secret could not be decrypted (wrong or missing key).") from None
