"""
Production configuration for TaskFlow.

Production requires explicitly supplied environment variables.
Development dotenv values must not silently become production
credentials.
"""

import os
import re

from django.core.exceptions import ImproperlyConfigured


# =========================================================
# Required production credentials
# =========================================================

_production_secret = os.environ.get(
    "DJANGO_SECRET_KEY",
    "",
)

if (
    len(_production_secret) < 50
    or len(set(_production_secret)) < 5
    or _production_secret.startswith("django-insecure-")
    or any(character.isspace() for character in _production_secret)
):
    raise ImproperlyConfigured(
        "Production requires a strong DJANGO_SECRET_KEY."
    )


# =========================================================
# Explicit production host allowlist
# =========================================================

_host_values = os.environ.get(
    "DJANGO_ALLOWED_HOSTS",
    "",
)

_production_hosts = [
    value.strip().lower()
    for value in _host_values.split(",")
]

_host_pattern = re.compile(
    r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    r"(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*"
)

if not _production_hosts or any(
    len(host) > 253
    or not _host_pattern.fullmatch(host)
    for host in _production_hosts
):
    raise ImproperlyConfigured(
        "Production requires explicit valid "
        "DJANGO_ALLOWED_HOSTS without wildcards, "
        "schemes or ports."
    )


# =========================================================
# Reuse existing application configuration
# =========================================================

from .settings import *  # noqa: F403


# =========================================================
# Production security settings
# =========================================================

SECRET_KEY = _production_secret
SECRET_KEY_FALLBACKS = []

DEBUG = False

ALLOWED_HOSTS = list(
    dict.fromkeys(_production_hosts)
)

SECURE_SSL_REDIRECT = True

SESSION_COOKIE_SECURE = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"

CSRF_COOKIE_SECURE = True
CSRF_COOKIE_SAMESITE = "Lax"

SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"

X_FRAME_OPTIONS = "DENY"

# Enable only after verifying the deployment proxy.
SECURE_PROXY_SSL_HEADER = None

# Initial host-only HSTS policy after successful live HTTPS verification.
SECURE_HSTS_SECONDS = 3600
SECURE_HSTS_INCLUDE_SUBDOMAINS = False
SECURE_HSTS_PRELOAD = False

# Production static asset collection destination.
STATIC_ROOT = BASE_DIR / "staticfiles"  # noqa: F405

# =========================================================
# Request resource protection
# =========================================================

# Preserve sufficient capacity for legitimate dynamic forms.
DATA_UPLOAD_MAX_MEMORY_SIZE = 2_621_440
DATA_UPLOAD_MAX_NUMBER_FIELDS = 1000

# Custom upload forms require one image per submission.
# Retain headroom for legitimate administrative operations.
DATA_UPLOAD_MAX_NUMBER_FILES = 10

# Stream larger uploads to temporary storage.
# This is not a maximum permitted file size.
FILE_UPLOAD_MAX_MEMORY_SIZE = 2_621_440
