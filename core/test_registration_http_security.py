"""
HTTP security regression tests for student registration.

Exercise malformed submissions, credential confidentiality
and response caching with CSRF enforcement enabled.
"""

from unittest.mock import patch
from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import check_password
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.views.debug import SafeExceptionReporterFilter

from core.models import StudentRegistrationRequest


class RegistrationHttpSecurityTests(TestCase):

    def setUp(self):

        self.client = Client(enforce_csrf_checks=True)

        self.url = reverse("student_register")

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)

        self.csrf_token = self.client.cookies[
            settings.CSRF_COOKIE_NAME
        ].value

        self.initial_users = get_user_model().objects.count()

        self.initial_requests = (
            StudentRegistrationRequest.objects.count()
        )

    def valid_data(self):

        return {
            "username": "http_security_student",
            "first_name": "Test",
            "last_name": "Student",
            "email": "http-security@example.com",
            "password1": "A7!mQ2#zK9$xP4@v",
            "password2": "A7!mQ2#zK9$xP4@v",
        }

    def assert_no_registration_created(self):

        self.assertEqual(
            get_user_model().objects.count(),
            self.initial_users,
        )

        self.assertEqual(
            StudentRegistrationRequest.objects.count(),
            self.initial_requests,
        )

    def assert_private_response(self, response):

        directives = {
            value.strip().lower()
            for value in response.headers[
                "Cache-Control"
            ].split(",")
        }

        for directive in (
            "private",
            "no-store",
            "no-cache",
            "max-age=0",
        ):

            self.assertIn(directive, directives)

    def test_unsupported_content_type_is_rejected(self):

        with patch(
            "core.auth_views.account_identity_transaction"
        ) as transaction:

            response = self.client.post(
                self.url,
                data=self.valid_data(),
                content_type="application/json",
                HTTP_X_CSRFTOKEN=self.csrf_token,
            )

        self.assertEqual(response.status_code, 400)

        transaction.assert_not_called()

        self.assert_no_registration_created()
        self.assert_private_response(response)

    def test_unexpected_file_is_rejected(self):

        data = self.valid_data()

        data["attachment"] = SimpleUploadedFile(
            "unexpected.txt",
            b"Harmless security test content",
            content_type="text/plain",
        )

        with patch(
            "core.auth_views.account_identity_transaction"
        ) as transaction:

            response = self.client.post(
                self.url,
                data=data,
                HTTP_X_CSRFTOKEN=self.csrf_token,
            )

        self.assertEqual(response.status_code, 400)

        transaction.assert_not_called()

        self.assert_no_registration_created()

    def test_duplicate_username_parameter_is_rejected(self):

        pairs = list(self.valid_data().items())

        pairs.append(
            ("username", "alternate_username")
        )

        with patch(
            "core.auth_views.account_identity_transaction"
        ) as transaction:

            response = self.client.post(
                self.url,
                data=urlencode(pairs),
                content_type=(
                    "application/x-www-form-urlencoded"
                ),
                HTTP_X_CSRFTOKEN=self.csrf_token,
            )

        self.assertEqual(response.status_code, 400)

        transaction.assert_not_called()

        self.assert_no_registration_created()

    def test_duplicate_password_parameter_is_rejected(self):

        pairs = list(self.valid_data().items())

        pairs.append(
            ("password1", "AlternateTestPassword!123")
        )

        with patch(
            "core.auth_views.account_identity_transaction"
        ) as transaction:

            response = self.client.post(
                self.url,
                data=urlencode(pairs),
                content_type=(
                    "application/x-www-form-urlencoded"
                ),
                HTTP_X_CSRFTOKEN=self.csrf_token,
            )

        self.assertEqual(response.status_code, 400)

        transaction.assert_not_called()

        self.assert_no_registration_created()

    def test_registration_responses_prevent_caching(self):

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assert_private_response(response)

        data = self.valid_data()
        data["first_name"] = ""

        response = self.client.post(
            self.url,
            data=data,
            HTTP_X_CSRFTOKEN=self.csrf_token,
        )

        self.assertEqual(response.status_code, 200)
        self.assert_private_response(response)

        self.assert_no_registration_created()

    def test_valid_submission_creates_only_pending_request(self):

        data = self.valid_data()

        response = self.client.post(
            self.url,
            data=urlencode(data),
            content_type=(
                "application/x-www-form-urlencoded"
            ),
            HTTP_X_CSRFTOKEN=self.csrf_token,
        )

        self.assertEqual(response.status_code, 302)

        self.assert_private_response(response)

        self.assertEqual(
            get_user_model().objects.count(),
            self.initial_users,
        )

        self.assertEqual(
            StudentRegistrationRequest.objects.count(),
            self.initial_requests + 1,
        )

        application = (
            StudentRegistrationRequest.objects.get(
                username=data["username"]
            )
        )

        self.assertEqual(
            application.status,
            StudentRegistrationRequest.Status.PENDING,
        )

        self.assertNotEqual(
            application.password_hash,
            data["password1"],
        )

        self.assertTrue(
            check_password(
                data["password1"],
                application.password_hash,
            )
        )

        self.assertNotIn(
            "_auth_user_id",
            self.client.session,
        )

    @override_settings(DEBUG=False)
    def test_sensitive_post_parameters_are_redacted(self):

        data = self.valid_data()
        data["password2"] = "DifferentPassword!123"

        response = self.client.post(
            self.url,
            data=data,
            HTTP_X_CSRFTOKEN=self.csrf_token,
        )

        self.assertEqual(response.status_code, 200)

        request = response.wsgi_request

        self.assertEqual(
            request.sensitive_post_parameters,
            "__ALL__",
        )

        reporter_filter = SafeExceptionReporterFilter()

        filtered = reporter_filter.get_post_parameters(
            request
        )

        for field in data:

            self.assertEqual(
                filtered[field],
                reporter_filter.cleansed_substitute,
            )

        self.assert_no_registration_created()

    def test_invalid_submission_does_not_echo_passwords(self):

        data = self.valid_data()
        data["password2"] = "DifferentPassword!123"

        response = self.client.post(
            self.url,
            data=data,
            HTTP_X_CSRFTOKEN=self.csrf_token,
        )

        self.assertEqual(response.status_code, 200)

        self.assertNotContains(
            response,
            data["password1"],
        )

        self.assertNotContains(
            response,
            data["password2"],
        )

        self.assert_no_registration_created()


    def seed_guard_records(self):
        """
        Create unrelated records that must remain unchanged
        during adversarial registration submissions.
        """

        user = get_user_model().objects.create_user(
            username="existing_guard_user",
            email="existing-guard@example.com",
            password="GuardTestPassword!123",
        )

        StudentRegistrationRequest.objects.create(
            username="pending_guard_user",
            first_name="Existing",
            last_name="Applicant",
            email="pending-guard@example.com",
            password_hash=user.password,
            status=StudentRegistrationRequest.Status.PENDING,
        )

    def account_snapshot(self):

        return {
            "users": list(
                get_user_model().objects
                .order_by("pk")
                .values()
            ),
            "registrations": list(
                StudentRegistrationRequest.objects
                .order_by("pk")
                .values()
            ),
        }

    def submit_registration(self, data):

        return self.client.post(
            self.url,
            data=urlencode(data),
            content_type=(
                "application/x-www-form-urlencoded"
            ),
            HTTP_X_CSRFTOKEN=self.csrf_token,
        )

    def test_sql_injection_username_is_rejected(self):

        self.seed_guard_records()
        before = self.account_snapshot()

        data = self.valid_data()

        data["username"] = "' OR '1'='1"

        response = self.submit_registration(data)

        self.assertEqual(response.status_code, 200)

        self.assertIn(
            "username",
            response.context["form"].errors,
        )

        self.assertEqual(
            self.account_snapshot(),
            before,
        )

    def test_sql_injection_email_is_rejected(self):

        self.seed_guard_records()
        before = self.account_snapshot()

        data = self.valid_data()

        data["email"] = "x' OR '1'='1@example.com"

        response = self.submit_registration(data)

        self.assertEqual(response.status_code, 200)

        self.assertIn(
            "email",
            response.context["form"].errors,
        )

        self.assertEqual(
            self.account_snapshot(),
            before,
        )

    def test_sql_like_name_is_stored_as_literal_data(self):

        self.seed_guard_records()
        before = self.account_snapshot()

        data = self.valid_data()

        data["first_name"] = "' OR '1'='1"
        data["last_name"] = "O'Connor"

        response = self.submit_registration(data)

        self.assertEqual(response.status_code, 302)

        application = (
            StudentRegistrationRequest.objects.get(
                username=data["username"]
            )
        )

        self.assertEqual(
            application.first_name,
            data["first_name"],
        )

        self.assertEqual(
            application.last_name,
            data["last_name"],
        )

        self.assertEqual(
            application.status,
            StudentRegistrationRequest.Status.PENDING,
        )

        self.assertEqual(
            list(
                get_user_model().objects
                .order_by("pk")
                .values()
            ),
            before["users"],
        )

        self.assertEqual(
            list(
                StudentRegistrationRequest.objects
                .exclude(pk=application.pk)
                .order_by("pk")
                .values()
            ),
            before["registrations"],
        )

    def test_sql_like_password_is_hashed_as_literal_data(self):

        self.seed_guard_records()
        before = self.account_snapshot()

        data = self.valid_data()

        password = "A7!mQ2#z' OR '1'='1"

        data["password1"] = password
        data["password2"] = password

        response = self.submit_registration(data)

        self.assertEqual(response.status_code, 302)

        application = (
            StudentRegistrationRequest.objects.get(
                username=data["username"]
            )
        )

        self.assertTrue(
            check_password(
                password,
                application.password_hash,
            )
        )

        self.assertNotEqual(
            application.password_hash,
            password,
        )

        self.assertEqual(
            application.status,
            StudentRegistrationRequest.Status.PENDING,
        )

        self.assertEqual(
            list(
                get_user_model().objects
                .order_by("pk")
                .values()
            ),
            before["users"],
        )

        self.assertEqual(
            list(
                StudentRegistrationRequest.objects
                .exclude(pk=application.pk)
                .order_by("pk")
                .values()
            ),
            before["registrations"],
        )

    def test_three_thousand_word_username_http_rejection(self):

        self.seed_guard_records()
        before = self.account_snapshot()

        data = self.valid_data()

        data["username"] = " ".join(
            ["student"] * 3000
        )

        self.assertEqual(
            len(data["username"].split()),
            3000,
        )

        with patch(
            "core.auth_views.make_password"
        ) as password_hasher:

            response = self.submit_registration(data)

        self.assertEqual(response.status_code, 200)

        errors = (
            response.context["form"]
            .errors.as_data()["username"]
        )

        self.assertIn(
            "max_length",
            [error.code for error in errors],
        )

        password_hasher.assert_not_called()

        self.assertEqual(
            self.account_snapshot(),
            before,
        )

    def test_oversized_password_fields_http_rejection(self):

        before = self.account_snapshot()

        for field in ("password1", "password2"):

            with self.subTest(field=field):

                data = self.valid_data()
                data[field] = "A" * 10000

                with patch(
                    "core.auth_views.make_password"
                ) as password_hasher:

                    response = (
                        self.submit_registration(data)
                    )

                self.assertEqual(
                    response.status_code,
                    200,
                )

                errors = (
                    response.context["form"]
                    .errors.as_data()[field]
                )

                self.assertIn(
                    "max_length",
                    [error.code for error in errors],
                )

                password_hasher.assert_not_called()

                self.assertNotContains(
                    response,
                    data[field],
                )

                self.assertEqual(
                    self.account_snapshot(),
                    before,
                )

    def test_maximum_length_password_http_preservation(self):

        data = self.valid_data()

        password = (
            " "
            + "A7!mQ2#z" * 15
            + "Aa7!Zx"
            + " "
        )

        self.assertEqual(len(password), 128)

        data["password1"] = password
        data["password2"] = password

        response = self.submit_registration(data)

        self.assertEqual(response.status_code, 302)

        application = (
            StudentRegistrationRequest.objects.get(
                username=data["username"]
            )
        )

        self.assertTrue(
            check_password(
                password,
                application.password_hash,
            )
        )

        self.assertFalse(
            check_password(
                password.strip(),
                application.password_hash,
            )
        )

        self.assertEqual(
            get_user_model().objects.count(),
            self.initial_users,
        )

        self.assertEqual(
            StudentRegistrationRequest.objects.count(),
            self.initial_requests + 1,
        )


    def assert_csrf_rejected(
        self,
        *,
        client=None,
        secure=False,
        headers=None,
    ):
        """
        Verify that CSRF rejection occurs before
        registration validation or persistence.
        """

        if client is None:
            client = self.client

        if headers is None:
            headers = {}

        before = self.account_snapshot()

        with patch(
            "core.auth_views.account_identity_transaction"
        ) as transaction:

            response = client.post(
                self.url,
                data=urlencode(self.valid_data()),
                content_type=(
                    "application/x-www-form-urlencoded"
                ),
                secure=secure,
                **headers,
            )

        self.assertEqual(response.status_code, 403)

        transaction.assert_not_called()

        self.assertEqual(
            self.account_snapshot(),
            before,
        )

    def test_csrf_missing_cookie_is_rejected(self):

        client = Client(
            enforce_csrf_checks=True
        )

        self.assert_csrf_rejected(
            client=client,
            headers={
                "HTTP_X_CSRFTOKEN": self.csrf_token,
            },
        )

    def test_csrf_missing_token_is_rejected(self):

        self.assert_csrf_rejected()

    def test_csrf_malformed_token_is_rejected(self):

        self.assert_csrf_rejected(
            headers={
                "HTTP_X_CSRFTOKEN": "invalid-token",
            },
        )

    def test_csrf_incorrect_well_formed_token_is_rejected(self):

        replacement = (
            "A" if self.csrf_token[0] != "A" else "B"
        )

        incorrect_token = (
            replacement + self.csrf_token[1:]
        )

        self.assertEqual(
            len(incorrect_token),
            len(self.csrf_token),
        )

        self.assertNotEqual(
            incorrect_token,
            self.csrf_token,
        )

        self.assert_csrf_rejected(
            headers={
                "HTTP_X_CSRFTOKEN": incorrect_token,
            },
        )

    def test_csrf_untrusted_origin_is_rejected(self):

        self.assert_csrf_rejected(
            headers={
                "HTTP_X_CSRFTOKEN": self.csrf_token,
                "HTTP_ORIGIN": "https://untrusted.example",
            },
        )

    def test_csrf_https_missing_referer_is_rejected(self):

        self.assert_csrf_rejected(
            secure=True,
            headers={
                "HTTP_X_CSRFTOKEN": self.csrf_token,
            },
        )

    def test_csrf_https_untrusted_referer_is_rejected(self):

        self.assert_csrf_rejected(
            secure=True,
            headers={
                "HTTP_X_CSRFTOKEN": self.csrf_token,
                "HTTP_REFERER": (
                    "https://untrusted.example/register/"
                ),
            },
        )

    def test_csrf_https_valid_same_origin_submission(self):

        data = self.valid_data()

        # Exercise the ordinary HTML form token rather
        # than relying exclusively on an HTTP header.
        data["csrfmiddlewaretoken"] = self.csrf_token

        response = self.client.post(
            self.url,
            data=urlencode(data),
            content_type=(
                "application/x-www-form-urlencoded"
            ),
            secure=True,
            HTTP_REFERER=(
                "https://testserver" + self.url
            ),
        )

        self.assertEqual(response.status_code, 302)

        self.assertEqual(
            get_user_model().objects.count(),
            self.initial_users,
        )

        self.assertEqual(
            StudentRegistrationRequest.objects.count(),
            self.initial_requests + 1,
        )

        application = (
            StudentRegistrationRequest.objects.get(
                username=data["username"]
            )
        )

        self.assertEqual(
            application.status,
            StudentRegistrationRequest.Status.PENDING,
        )

        self.assertTrue(
            check_password(
                data["password1"],
                application.password_hash,
            )
        )
