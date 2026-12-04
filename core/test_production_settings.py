"""
Security regression tests for production configuration.

Use isolated subprocesses to verify startup validation
without modifying development credentials or settings.
"""

import os
import secrets
import subprocess
import sys

from django.conf import settings
from django.test import SimpleTestCase


class ProductionSettingsTests(SimpleTestCase):

    def run_production(
        self,
        *,
        secret=None,
        hosts=None,
        code=None,
    ):

        environment = os.environ.copy()

        # Never inherit the real development secret.
        environment.pop("DJANGO_SECRET_KEY", None)
        environment.pop("DJANGO_ALLOWED_HOSTS", None)
        environment.pop("PYTHONOPTIMIZE", None)

        environment["DJANGO_SETTINGS_MODULE"] = (
            "config.production"
        )

        if secret is not None:
            environment["DJANGO_SECRET_KEY"] = secret

        if hosts is not None:
            environment["DJANGO_ALLOWED_HOSTS"] = hosts

        if code is None:
            code = (
                "import django; "
                "django.setup(); "
                "print('PRODUCTION_STARTUP_OK')"
            )

        return subprocess.run(
            [sys.executable, "-c", code],
            cwd=settings.BASE_DIR,
            env=environment,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

    def temporary_secret(self):

        # Ephemeral test credential, never persisted.
        return secrets.token_urlsafe(64)

    def assert_rejected(self, result, message):

        self.assertNotEqual(
            result.returncode,
            0,
        )

        self.assertIn(
            "ImproperlyConfigured",
            result.stderr,
        )

        self.assertIn(
            message,
            result.stderr,
        )

        self.assertNotIn(
            "PRODUCTION_STARTUP_OK",
            result.stdout,
        )

    def test_missing_secret_is_rejected(self):

        result = self.run_production(
            hosts="taskflow.example.com",
        )

        self.assert_rejected(
            result,
            "Production requires a strong DJANGO_SECRET_KEY",
        )

    def test_empty_secret_is_rejected(self):

        result = self.run_production(
            secret="",
            hosts="taskflow.example.com",
        )

        self.assert_rejected(
            result,
            "Production requires a strong DJANGO_SECRET_KEY",
        )

    def test_short_secret_is_rejected(self):

        result = self.run_production(
            secret="short-test-secret",
            hosts="taskflow.example.com",
        )

        self.assert_rejected(
            result,
            "Production requires a strong DJANGO_SECRET_KEY",
        )

    def test_low_diversity_secret_is_rejected(self):

        result = self.run_production(
            secret="abcd" * 20,
            hosts="taskflow.example.com",
        )

        self.assert_rejected(
            result,
            "Production requires a strong DJANGO_SECRET_KEY",
        )

    def test_development_style_secret_is_rejected(self):

        result = self.run_production(
            secret=(
                "django-insecure-"
                + self.temporary_secret()
            ),
            hosts="taskflow.example.com",
        )

        self.assert_rejected(
            result,
            "Production requires a strong DJANGO_SECRET_KEY",
        )

    def test_secret_with_whitespace_is_rejected(self):

        result = self.run_production(
            secret=self.temporary_secret() + " ",
            hosts="taskflow.example.com",
        )

        self.assert_rejected(
            result,
            "Production requires a strong DJANGO_SECRET_KEY",
        )

    def test_missing_hosts_are_rejected(self):

        result = self.run_production(
            secret=self.temporary_secret(),
        )

        self.assert_rejected(
            result,
            "Production requires explicit valid",
        )

    def test_malformed_hosts_are_rejected(self):

        invalid_hosts = (
            "",
            "*",
            "*.example.com",
            ".example.com",
            "https://taskflow.example.com",
            "taskflow.example.com:443",
            "taskflow.example.com/path",
            "taskflow.example.com,",
            "-taskflow.example.com",
            "taskflow..example.com",
            "a" * 64 + ".example.com",
        )

        secret = self.temporary_secret()

        for hosts in invalid_hosts:

            with self.subTest(hosts=hosts):

                result = self.run_production(
                    secret=secret,
                    hosts=hosts,
                )

                self.assert_rejected(
                    result,
                    "Production requires explicit valid",
                )

    def test_valid_production_configuration(self):

        code = """
import os
import django

django.setup()

from django.conf import settings

assert settings.DEBUG is False

assert settings.SECRET_KEY == os.environ["DJANGO_SECRET_KEY"]
assert settings.SECRET_KEY_FALLBACKS == []

assert settings.ALLOWED_HOSTS == [
    "taskflow.example.com",
    "www.taskflow.example.com",
]

assert settings.SECURE_SSL_REDIRECT is True

assert settings.SESSION_COOKIE_SECURE is True
assert settings.SESSION_COOKIE_HTTPONLY is True
assert settings.SESSION_COOKIE_SAMESITE == "Lax"

assert settings.CSRF_COOKIE_SECURE is True
assert settings.CSRF_COOKIE_SAMESITE == "Lax"

assert settings.SECURE_CONTENT_TYPE_NOSNIFF is True
assert settings.SECURE_REFERRER_POLICY == "same-origin"
assert settings.SECURE_CROSS_ORIGIN_OPENER_POLICY == "same-origin"
assert settings.X_FRAME_OPTIONS == "DENY"

assert settings.SESSION_ENGINE == "core.cart_session_backend"

assert (
    "core.session_security.SessionGenerationMiddleware"
    in settings.MIDDLEWARE
)

assert settings.STATIC_ROOT == settings.BASE_DIR / "staticfiles"

print("PRODUCTION_STARTUP_OK")
"""

        result = self.run_production(
            secret=self.temporary_secret(),
            hosts=(
                "TaskFlow.Example.com, "
                "www.taskflow.example.com, "
                "taskflow.example.com"
            ),
            code=code,
        )

        self.assertEqual(result.returncode, 0)

        self.assertIn(
            "PRODUCTION_STARTUP_OK",
            result.stdout,
        )

    def test_production_does_not_load_dotenv(self):

        code = """
from unittest.mock import patch

with patch(
    "dotenv.load_dotenv",
    side_effect=AssertionError(
        "Production attempted to load development dotenv."
    ),
) as mocked:

    import django
    django.setup()

    mocked.assert_not_called()

print("PRODUCTION_STARTUP_OK")
"""

        result = self.run_production(
            secret=self.temporary_secret(),
            hosts="taskflow.example.com",
            code=code,
        )

        self.assertEqual(result.returncode, 0)

        self.assertIn(
            "PRODUCTION_STARTUP_OK",
            result.stdout,
        )


    def run_transport_test(self, assertions):

        code = """
import django

django.setup()

from django.test import Client
from unittest.mock import patch

client = Client(enforce_csrf_checks=True)
host = "taskflow.example.com"
"""

        # Prevent these HTTP diagnostics from accessing
        # the working application database.
        code += (
            "\nwith patch("
            "\"django.db.backends.base.base."
            "BaseDatabaseWrapper.cursor\", "
            "side_effect=AssertionError("
            "\"Unexpected database access\")"
            "):\n"
        )

        import textwrap

        code += textwrap.indent(
            assertions.strip(),
            "    ",
        )

        code += '\nprint("TRANSPORT_SECURITY_OK")\n'

        result = self.run_production(
            secret=self.temporary_secret(),
            hosts="taskflow.example.com",
            code=code,
        )

        self.assertEqual(
            result.returncode,
            0,
            msg=result.stderr,
        )

        self.assertIn(
            "TRANSPORT_SECURITY_OK",
            result.stdout,
        )

    def test_http_request_redirects_to_https(self):

        self.run_transport_test("""
response = client.get(
    "/accounts/login/?next=/catalog/",
    HTTP_HOST=host,
    secure=False,
)

assert response.status_code == 301, response.status_code

assert response["Location"] == (
    "https://taskflow.example.com"
    "/accounts/login/?next=/catalog/"
), response["Location"]
""")

    def test_secure_request_reaches_application(self):

        self.run_transport_test("""
response = client.get(
    "/production-transport-test-missing/",
    HTTP_HOST=host,
    secure=True,
)

assert response.status_code == 404, response.status_code

assert b"Page not found" in response.content
assert b"TaskFlow" in response.content

assert "Location" not in response.headers
""")

    def test_unapproved_host_is_rejected(self):

        self.run_transport_test("""
for secure in (False, True):

    response = client.get(
        "/production-transport-test-missing/",
        HTTP_HOST="unapproved.example.com",
        secure=secure,
    )

    assert response.status_code == 400, (
        secure,
        response.status_code,
    )

    assert "Location" not in response.headers
""")

    def test_untrusted_forwarded_proto_cannot_bypass_https(self):

        self.run_transport_test("""
response = client.get(
    "/accounts/login/",
    HTTP_HOST=host,
    HTTP_X_FORWARDED_PROTO="https",
    secure=False,
)

assert response.status_code == 301, response.status_code

assert response["Location"] == (
    "https://taskflow.example.com/accounts/login/"
)
""")


    def test_production_session_cookie_attributes(self):

        self.run_transport_test("""
from django.conf import settings
from django.contrib.sessions.middleware import SessionMiddleware
from django.http import HttpResponse
from django.test import RequestFactory

request = RequestFactory().get(
    "/",
    secure=True,
    HTTP_HOST=host,
)

middleware = SessionMiddleware(
    lambda request: HttpResponse("OK")
)

middleware.process_request(request)

# Initialize a synthetic session without reading
# or modifying the working application database.
request.session["security_probe"] = True

request.session._session_key = "a" * 32

with patch.object(
    request.session,
    "save",
    return_value=None,
) as mocked_save:

    response = middleware.process_response(
        request,
        HttpResponse("OK"),
    )

    mocked_save.assert_called_once()

cookie = response.cookies[
    settings.SESSION_COOKIE_NAME
]

assert cookie.value == "a" * 32
assert bool(cookie["secure"])
assert bool(cookie["httponly"])
assert cookie["samesite"] == "Lax"
assert cookie["domain"] == ""
assert cookie["path"] == "/"

assert int(cookie["max-age"]) > 0
""")

    def test_production_csrf_cookie_attributes(self):

        self.run_transport_test("""
from django.conf import settings

response = client.get(
    "/accounts/login/",
    HTTP_HOST=host,
    secure=True,
)

assert response.status_code == 200, response.status_code

assert settings.CSRF_USE_SESSIONS is False

cookie = response.cookies[
    settings.CSRF_COOKIE_NAME
]

assert len(cookie.value) == 32
assert bool(cookie["secure"])
assert cookie["samesite"] == "Lax"
assert cookie["domain"] == ""
assert cookie["path"] == "/"

# Preserve the existing JavaScript-compatible
# CSRF cookie policy pending dependency inspection.
assert not bool(cookie["httponly"])

assert b"csrfmiddlewaretoken" in response.content
""")


    def test_production_response_security_headers(self):

        self.run_transport_test("""
expected_headers = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Cross-Origin-Opener-Policy": "same-origin",
}

endpoints = (
    ("/accounts/login/", 200),
    ("/production-header-test-missing/", 404),
)

for url, expected_status in endpoints:

    response = client.get(
        url,
        HTTP_HOST=host,
        secure=True,
    )

    assert response.status_code == expected_status, (
        url,
        response.status_code,
    )

    for header, expected_value in expected_headers.items():

        actual_value = response.headers.get(header)

        assert actual_value == expected_value, (
            url,
            header,
            actual_value,
        )
""")

    def test_staged_hsts_applies_only_to_https(self):

        self.run_transport_test("""
from django.test import override_settings

# Simulate the planned initial production HSTS policy
# without permanently changing the application settings.
with override_settings(
    SECURE_HSTS_SECONDS=3600,
    SECURE_HSTS_INCLUDE_SUBDOMAINS=False,
    SECURE_HSTS_PRELOAD=False,
):

    staged_client = Client(
        enforce_csrf_checks=True
    )

    secure_response = staged_client.get(
        "/production-hsts-test-missing/",
        HTTP_HOST=host,
        secure=True,
    )

    assert secure_response.status_code == 404

    assert secure_response.headers.get(
        "Strict-Transport-Security"
    ) == "max-age=3600"

    insecure_response = staged_client.get(
        "/production-hsts-test-missing/",
        HTTP_HOST=host,
        secure=False,
    )

    assert insecure_response.status_code == 301

    assert "Strict-Transport-Security" not in (
        insecure_response.headers
    )

    assert insecure_response["Location"].startswith(
        "https://taskflow.example.com/"
    )
""")

    def test_production_request_body_size_boundary(self):

        self.run_transport_test("""
from django.conf import settings
from django.core.exceptions import RequestDataTooBig
from django.test import RequestFactory

factory = RequestFactory()

limit = settings.DATA_UPLOAD_MAX_MEMORY_SIZE

assert limit == 2_621_440
assert settings.FILE_UPLOAD_MAX_MEMORY_SIZE == 2_621_440

accepted = factory.generic(
    "POST",
    "/",
    data=b"x" * limit,
    content_type="application/octet-stream",
    secure=True,
)

assert len(accepted.body) == limit

rejected = factory.generic(
    "POST",
    "/",
    data=b"x" * (limit + 1),
    content_type="application/octet-stream",
    secure=True,
)

try:
    rejected.body
except RequestDataTooBig:
    pass
else:
    raise AssertionError(
        "Oversized request body was accepted."
    )
""")

    def test_production_request_parameter_boundary(self):

        self.run_transport_test("""
from django.conf import settings
from django.core.exceptions import TooManyFieldsSent
from django.test import RequestFactory

factory = RequestFactory()

limit = settings.DATA_UPLOAD_MAX_NUMBER_FIELDS

assert limit == 1000

for count in (limit, limit + 1):

    payload = "&".join(
        ["probe=x"] * count
    )

    for method in ("GET", "POST"):

        if method == "GET":
            request = factory.get(
                "/?" + payload,
                secure=True,
            )
        else:
            request = factory.generic(
                "POST",
                "/",
                data=payload,
                content_type=(
                    "application/x-www-form-urlencoded"
                ),
                secure=True,
            )

        try:
            parameters = (
                request.GET
                if method == "GET"
                else request.POST
            )

        except TooManyFieldsSent:
            assert count == limit + 1

        else:
            assert count == limit
            assert len(
                parameters.getlist("probe")
            ) == limit
""")

    def test_production_multipart_file_count_boundary(self):

        self.run_transport_test("""
from django.conf import settings
from django.core.exceptions import TooManyFilesSent
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory

factory = RequestFactory()

limit = settings.DATA_UPLOAD_MAX_NUMBER_FILES

assert limit == 10

for count in (1, limit, limit + 1):

    uploads = [
        SimpleUploadedFile(
            f"probe-{index}.txt",
            b"resource-test",
            content_type="text/plain",
        )
        for index in range(count)
    ]

    request = factory.post(
        "/",
        data={"uploads": uploads},
        secure=True,
    )

    try:
        try:
            files = request.FILES

        except TooManyFilesSent:
            assert count == limit + 1

        else:
            assert count <= limit
            assert len(
                files.getlist("uploads")
            ) == count

    finally:
        request.close()

        for upload in uploads:
            upload.close()
""")
