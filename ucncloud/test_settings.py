"""Offline and PostgreSQL test settings; NEVER deploy these settings."""
import os
os.environ.setdefault("DJANGO_SECRET_KEY", "TEST-ONLY-DO-NOT-USE-IN-PRODUCTION-" + "x" * 50)
os.environ.setdefault("PUBLIC_BASE_URL", "https://vmid.test.invalid")
os.environ.setdefault("OIDC_ISSUER", "https://id.test.invalid/realm")
os.environ.setdefault("OIDC_CLIENT_ID", "test-client")
os.environ.setdefault("OIDC_CLIENT_SECRET", "test-secret")
os.environ.setdefault("OIDC_TEACHER_GROUP", "teachers")
os.environ.setdefault("OIDC_ADMIN_GROUP", "admins")
os.environ.setdefault("POSTGRES_PASSWORD", "test-password")
from .settings import *  # noqa:F403
SECRET_KEY = "test-only" * 10
ALLOWED_HOSTS = ["testserver", "localhost", "127.0.0.1"]
SECURE_SSL_REDIRECT = False
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
SECURE_HSTS_SECONDS = 0
STORAGES["staticfiles"] = {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}
if os.getenv("TEST_PG_HOST"):
    DATABASES["default"] = {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.getenv("TEST_PG_DB", "postgres"),
        "USER": os.getenv("TEST_PG_USER", "postgres"),
        "PASSWORD": os.getenv("TEST_PG_PASSWORD", ""),
        "HOST": os.getenv("TEST_PG_HOST"),
        "PORT": os.getenv("TEST_PG_PORT", "5432"),
        "TEST": {"NAME": "test_vmid_registry"},
    }
else:
    DATABASES["default"] = {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / ".test-db.sqlite3"}
