
"""
Django settings for bestBilling.
"""

from pathlib import Path
import os
from dotenv import load_dotenv
import dj_database_url

BASE_DIR = Path(__file__).resolve().parent.parent

load_dotenv(BASE_DIR / ".env")


def env_list(name, default=""):
    return [
        item.strip()
        for item in os.getenv(name, default).split(",")
        if item.strip()
    ]


def env_bool(name, default=False):
    return os.getenv(name, str(default)).lower() in (
        "true", "1", "yes", "on"
    )


# =====================================================
# SECURITY
# =====================================================

SECRET_KEY = os.getenv("DJANGO_SECRET_KEY")

CRON_SECRET = os.getenv("CRON_SECRET")

DEBUG = env_bool("DEBUG", False)

if not SECRET_KEY:
    raise RuntimeError("DJANGO_SECRET_KEY is missing from .env")


ALLOWED_HOSTS = env_list("ALLOWED_HOSTS")

TENANT_BASE_DOMAIN = os.getenv("TENANT_BASE_DOMAIN", "bestallies.top")

CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS")

SECURE_PROXY_SSL_HEADER = (
    "HTTP_X_FORWARDED_PROTO",
    "https"
)


# =====================================================
# CORS
# =====================================================

CORS_ALLOWED_ORIGINS = env_list("CORS_ALLOWED_ORIGINS")

CORS_ALLOW_CREDENTIALS = env_bool(
    "CORS_ALLOW_CREDENTIALS", True
)


# =====================================================
# APPLICATIONS
# =====================================================

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",

    "rest_framework",
    "core",
    "billing",
    "corsheaders",
    "tenants",
]


# =====================================================
# MIDDLEWARE
# =====================================================

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "core.middleware.TenantMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]


# =====================================================
# URLS
# =====================================================

ROOT_URLCONF = "bestBilling.urls"

WSGI_APPLICATION = "bestBilling.wsgi.application"


# =====================================================
# TEMPLATES
# =====================================================

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "core.branding.branding",
            ],
        },
    },
]


# =====================================================
# DATABASE
# =====================================================

DATABASE_URL = os.getenv("DATABASE_URL")
if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL is required; configure PostgreSQL.")

DATABASES = {
    "default": dj_database_url.parse(
        DATABASE_URL,
        conn_max_age=60,
        conn_health_checks=True,
        ssl_require=env_bool("DATABASE_SSL_REQUIRE", not DEBUG),
    )
}

if DATABASES["default"]["ENGINE"] != "django.db.backends.postgresql":
    raise RuntimeError("DATABASE_URL must use PostgreSQL (postgres:// or postgresql://).")


# =====================================================
# PASSWORD VALIDATION
# =====================================================

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]


# =====================================================
# INTERNATIONALIZATION
# =====================================================

LANGUAGE_CODE = "en-us"

TIME_ZONE = os.getenv("TIME_ZONE", "Africa/Nairobi")

USE_I18N = True

USE_TZ = True


# =====================================================
# STATIC FILES
# =====================================================

STATIC_URL = "/static/"

STATIC_ROOT = BASE_DIR / "staticfiles"

STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}


# =====================================================
# DEFAULT PRIMARY KEY
# =====================================================

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"


# =====================================================
# MPESA
# =====================================================

MPESA_CONSUMER_KEY = os.getenv("MPESA_CONSUMER_KEY")
MPESA_CONSUMER_SECRET = os.getenv("MPESA_CONSUMER_SECRET")
MPESA_SHORTCODE = os.getenv("MPESA_SHORTCODE")
MPESA_PASSKEY = os.getenv("MPESA_PASSKEY")
MPESA_CALLBACK_URL = os.getenv("MPESA_CALLBACK_URL")
MPESA_INITIATOR = os.getenv("MPESA_INITIATOR")
MPESA_INITIATOR_PASSWORD = os.getenv("MPESA_INITIATOR_PASSWORD")
MPESA_SECURITY_CREDENTIAL = os.getenv("MPESA_SECURITY_CREDENTIAL")

MPESA_BASE_URL = os.getenv(
    "MPESA_BASE_URL",
    "https://api.safaricom.co.ke"
)
MPESA_ALLOW_SHARED_CREDENTIALS = env_bool(
    "MPESA_ALLOW_SHARED_CREDENTIALS",
    False,
)

# Legacy compatibility
CONSUMER_KEY = MPESA_CONSUMER_KEY
CONSUMER_SECRET = MPESA_CONSUMER_SECRET
BASE_URL = MPESA_BASE_URL


# =====================================================
# MIKROTIK API
# =====================================================

MIKROTIK_HOST = os.getenv("MIKROTIK_HOST", "127.0.0.1")
MIKROTIK_USERNAME = os.getenv("MIKROTIK_USERNAME", "admin")
MIKROTIK_PASSWORD = os.getenv("MIKROTIK_PASSWORD", "")
MIKROTIK_PORT = int(os.getenv("MIKROTIK_PORT", "8728"))
MIKROTIK_USE_SSL = env_bool("MIKROTIK_USE_SSL", False)


# =====================================================
# MIKROTIK HOTSPOT
# =====================================================

MIKROTIK_HOTSPOT_NAME = os.getenv(
    "MIKROTIK_HOTSPOT_NAME",
    "bestallies_hotspot"
)

MIKROTIK_PROFILE = os.getenv(
    "MIKROTIK_PROFILE",
    "default"
)

MIKROTIK_ROUTER_ID = int(
    os.getenv("MIKROTIK_ROUTER_ID", "2")
)


# =====================================================
# MIKROTIK SSH / TUNNEL
# =====================================================

MIKROTIK_SSH_USER = os.getenv(
    "MIKROTIK_SSH_USER",
    MIKROTIK_USERNAME
)

MIKROTIK_SSH_PASSWORD = os.getenv(
    "MIKROTIK_SSH_PASSWORD",
    MIKROTIK_PASSWORD
)

MIKROTIK_TUNNEL_PORT = int(
    os.getenv("MIKROTIK_TUNNEL_PORT", "8728")
)

# Legacy compatibility
MIKROTIK_CONFIG = {
    "host": MIKROTIK_HOST,
    "ssh_user": MIKROTIK_SSH_USER,
    "ssh_password": MIKROTIK_SSH_PASSWORD,
    "tunnel_port": MIKROTIK_TUNNEL_PORT,
}


# =====================================================
# TENANT CONFIGURATION
# =====================================================

TENANT_MIDDLEWARE_ENABLED = env_bool(
    "TENANT_MIDDLEWARE_ENABLED",
    True
)


# =====================================================
# LOGIN
# =====================================================

LOGIN_URL = "/login/"

LOGIN_REDIRECT_URL = "/app/"

# The hardcoded FREE123 test voucher is OFF unless explicitly enabled.
ENABLE_TEST_VOUCHER = os.environ.get("ENABLE_TEST_VOUCHER", "0") == "1"
