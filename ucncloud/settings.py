"""Production settings: PostgreSQL, OIDC, server-side sessions, HTTPS."""
import os
from pathlib import Path
from urllib.parse import urlsplit
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent

def required(name):
    value = os.getenv(name)
    if not value or not value.strip() or value.startswith("REPLACE_"):
        raise ImproperlyConfigured(f"Missing environment variable {name}")
    return value

def https_url(name, *, origin=False):
    value = required(name)
    u = urlsplit(value)
    if u.scheme != "https" or not u.hostname or u.username or u.password or u.query or u.fragment:
        raise ImproperlyConfigured(f"{name} must be a trusted HTTPS URL")
    if origin and u.path not in ("", "/"):
        raise ImproperlyConfigured(f"{name} must be an origin, without a path")
    return value.rstrip("/") if origin else value

SECRET_KEY = required("DJANGO_SECRET_KEY")
if len(SECRET_KEY) < 50:
    raise ImproperlyConfigured("DJANGO_SECRET_KEY must contain at least 50 characters")
DEBUG = False
PUBLIC_BASE_URL = https_url("PUBLIC_BASE_URL", origin=True)
OIDC_ISSUER = https_url("OIDC_ISSUER")
OIDC_METADATA_URL = OIDC_ISSUER.rstrip("/") + "/.well-known/openid-configuration"
OIDC_CLIENT_ID = required("OIDC_CLIENT_ID")
OIDC_CLIENT_SECRET = required("OIDC_CLIENT_SECRET")
OIDC_GROUP_CLAIM = os.getenv("OIDC_GROUP_CLAIM", "groups")
OIDC_TEACHER_GROUP = required("OIDC_TEACHER_GROUP")
OIDC_ADMIN_GROUP = required("OIDC_ADMIN_GROUP")
if OIDC_TEACHER_GROUP == OIDC_ADMIN_GROUP:
    raise ImproperlyConfigured("OIDC teacher and admin role values must differ")
OIDC_SCOPES = os.getenv("OIDC_SCOPES", "openid profile email")
if "openid" not in OIDC_SCOPES.split():
    raise ImproperlyConfigured("OIDC_SCOPES must include openid")
LOGIN_MAX_AGE = 2 * 60 * 60

ALLOWED_HOSTS = [urlsplit(PUBLIC_BASE_URL).hostname, "localhost", "127.0.0.1"]
CSRF_TRUSTED_ORIGINS = [PUBLIC_BASE_URL]
ROOT_URLCONF = "ucncloud.urls"
WSGI_APPLICATION = "ucncloud.wsgi.application"
INSTALLED_APPS = [
    "django.contrib.contenttypes", "django.contrib.sessions", "django.contrib.messages",
    "django.contrib.staticfiles", "registry.apps.RegistryConfig",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "registry.auth.IdentityMiddleware",
    "registry.auth.SecurityHeadersMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [], "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.contrib.messages.context_processors.messages",
    ]},
}]
DATABASES = {"default": {
    "ENGINE": "django.db.backends.postgresql",
    "NAME": os.getenv("POSTGRES_DB", "vmid"),
    "USER": os.getenv("POSTGRES_USER", "vmid"),
    "PASSWORD": required("POSTGRES_PASSWORD"),
    "HOST": os.getenv("POSTGRES_HOST", "db"),
    "PORT": os.getenv("POSTGRES_PORT", "5432"),
    "CONN_MAX_AGE": 60,
    "CONN_HEALTH_CHECKS": True,
    "OPTIONS": {"connect_timeout": 5},
}}
LANGUAGE_CODE = "da"
TIME_ZONE = "Europe/Copenhagen"
USE_I18N = True
USE_TZ = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}
SESSION_ENGINE = "django.contrib.sessions.backends.db"
SESSION_COOKIE_SECURE = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_AGE = LOGIN_MAX_AGE
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
CSRF_COOKIE_SECURE = True
CSRF_COOKIE_HTTPONLY = True
CSRF_COOKIE_SAMESITE = "Lax"
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = True
SECURE_REDIRECT_EXEMPT = [r"^health/$"]
SECURE_HSTS_SECONDS = 3600
SECURE_HSTS_INCLUDE_SUBDOMAINS = False
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "no-referrer"
X_FRAME_OPTIONS = "DENY"
DATA_UPLOAD_MAX_MEMORY_SIZE = 256 * 1024
