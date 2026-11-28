"""
Regression tests for TaskFlow's session generation security.

Verify that ordinary profile updates cannot accidentally
overwrite the generation managed by account lifecycle services.
"""

from unittest.mock import patch
from asgiref.sync import async_to_sync
from django.conf import settings
from django.contrib.auth import (
    SESSION_KEY,
    aauthenticate,
    authenticate,
    get_user_model,
    login,
)
from django.contrib.auth.backends import ModelBackend
from django.contrib.sessions.backends.db import SessionStore
from django.db.models import F
from django.shortcuts import resolve_url
from django.test import Client, RequestFactory, TestCase
from django.urls import reverse
from .models import UserProfile
from .session_security import SESSION_GENERATION_KEY
from .user_lifecycle_services import change_account_status


class SessionGenerationModelTests(TestCase):
    """
    Protect account session generations against stale
    model instances and unintended profile updates.
    """

    @classmethod
    def setUpTestData(cls):
        """Create an isolated account and its profile."""

        cls.user = get_user_model().objects.create_user(
            username="session_generation_test",
            email="session.generation@example.com",
        )

    def test_new_profile_has_initial_generation(self):
        """
        Automatically created profiles must receive
        the initial session generation.
        """

        profile = UserProfile.objects.get(
            user=self.user
        )

        self.assertEqual(
            profile.session_generation,
            1,
        )

    def test_stale_profile_save_preserves_current_generation(self):
        """
        An outdated profile instance must not overwrite
        a generation advanced by a lifecycle operation.
        """

        stale_profile = UserProfile.objects.get(
            user=self.user
        )

        self.assertEqual(
            stale_profile.session_generation,
            1,
        )

        # Simulate the atomic lifecycle generation increment.
        UserProfile.objects.filter(
            user=self.user
        ).update(
            session_generation=F("session_generation") + 1
        )

        # The existing Python object retains its old value.
        self.assertEqual(
            stale_profile.session_generation,
            1,
        )

        # Perform a normal profile update using that object.
        stale_profile.bio = "Updated profile biography."
        stale_profile.save()

        stale_profile.refresh_from_db()

        # Both the new biography and the current security
        # generation must be preserved.
        self.assertEqual(
            stale_profile.bio,
            "Updated profile biography.",
        )

        self.assertEqual(
            stale_profile.session_generation,
            2,
        )

    def test_explicit_generation_save_is_rejected(self):
        """
        Ordinary model saves must not explicitly modify
        the security-managed generation field.
        """

        profile = UserProfile.objects.get(
            user=self.user
        )

        profile.session_generation = 10

        with self.assertRaisesMessage(
            ValueError,
            "Session generation must be managed",
        ):

            profile.save(
                update_fields=["session_generation"]
            )

        profile.refresh_from_db()

        self.assertEqual(
            profile.session_generation,
            1,
        )

class SessionGenerationSecurityTests(TestCase):
    """
    Verify authentication session invalidation across
    account lifecycle transitions and delayed login requests.
    """

    PASSWORD = "SessionSecurity!123"

    @classmethod
    def setUpTestData(cls):
        """Create isolated administrative account fixtures."""

        User = get_user_model()

        # The lifecycle administrator must be authorized
        # to manage another application administrator.
        cls.administrator = User.objects.create_superuser(
            username="session_security_admin",
            email="session.admin@example.com",
            password=cls.PASSWORD,
        )

        cls.administrator.profile.role = (
            UserProfile.Role.ADMIN
        )

        cls.administrator.profile.save(
            update_fields=["role"]
        )

        # Use a second administrator so successful access
        # to a protected endpoint can be verified directly.
        cls.target = User.objects.create_user(
            username="session_security_target",
            email="session.target@example.com",
            password=cls.PASSWORD,
        )

        cls.target.profile.role = (
            UserProfile.Role.ADMIN
        )

        cls.target.profile.save(
            update_fields=["role"]
        )

    def setUp(self):
        """Resolve the protected administrative endpoint."""

        self.protected_url = reverse(
            "user_management:user_list"
        )

    def get_generation(self):
        """Retrieve the current stored session generation."""

        return UserProfile.objects.values_list(
            "session_generation",
            flat=True,
        ).get(
            user_id=self.target.pk
        )

    def authenticate_target(self):
        """Authenticate through the actual configured backend."""

        return authenticate(
            username=self.target.username,
            password=self.PASSWORD,
        )

    def login_target(self, client):
        """Establish a credential-based authenticated session."""

        self.assertTrue(
            client.login(
                username=self.target.username,
                password=self.PASSWORD,
            )
        )

    def change_target_status(self, is_active):
        """Execute the actual account lifecycle service."""

        return change_account_status(
            administrator=self.administrator,
            account_id=self.target.pk,
            is_active=is_active,
        )

    def assert_session_rejected(self, client):
        """
        Verify that an invalid session cannot access
        the protected administrative endpoint.
        """

        response = client.get(
            self.protected_url
        )

        self.assertRedirects(
            response,
            (
                f"{resolve_url(settings.LOGIN_URL)}"
                f"?next={self.protected_url}"
            ),
            fetch_redirect_response=False,
        )

        self.assertFalse(
            response.wsgi_request.user.is_authenticated
        )

        self.assertNotIn(
            SESSION_KEY,
            client.session,
        )

        self.assertNotIn(
            SESSION_GENERATION_KEY,
            client.session,
        )

    def test_current_generation_allows_access(self):
        """
        Valid credentials and a current generation must
        establish a usable authenticated session.
        """

        self.login_target(self.client)

        self.assertEqual(
            self.client.session[SESSION_GENERATION_KEY],
            self.get_generation(),
        )

        response = self.client.get(
            self.protected_url
        )

        self.assertEqual(
            response.status_code,
            200,
        )

        self.assertTrue(
            response.wsgi_request.user.is_authenticated
        )

    def test_lifecycle_advances_generation_and_allows_fresh_login(self):
        """
        Each successful lifecycle transition must advance
        the generation without changing the user's password.
        """

        initial_generation = self.get_generation()

        self.login_target(self.client)

        original_password = (
            get_user_model().objects.get(
                pk=self.target.pk
            ).password
        )

        self.change_target_status(False)

        self.assertEqual(
            self.get_generation(),
            initial_generation + 1,
        )

        # Deactivated accounts must not authenticate.
        self.assertIsNone(
            self.authenticate_target()
        )

        self.change_target_status(True)

        self.assertEqual(
            self.get_generation(),
            initial_generation + 2,
        )

        # The original authenticated session is invalid.
        self.assert_session_rejected(self.client)

        # Reactivation must preserve the password.
        self.target.refresh_from_db()

        self.assertEqual(
            self.target.password,
            original_password,
        )

        # Fresh authentication receives the new generation.
        self.login_target(self.client)

        self.assertEqual(
            self.client.session[SESSION_GENERATION_KEY],
            initial_generation + 2,
        )

        response = self.client.get(
            self.protected_url
        )

        self.assertEqual(
            response.status_code,
            200,
        )

    def test_restored_obsolete_session_is_rejected(self):
        """
        Even if an obsolete authenticated session is
        persisted after reactivation, it must be rejected.
        """

        self.login_target(self.client)

        # Preserve the complete original authentication
        # session before the lifecycle service removes it.
        original_session_data = dict(
            self.client.session.items()
        )

        original_generation = (
            original_session_data[SESSION_GENERATION_KEY]
        )

        self.change_target_status(False)
        self.change_target_status(True)

        self.assertEqual(
            self.get_generation(),
            original_generation + 2,
        )

        # Deliberately recreate the obsolete session record.
        # This simulates delayed session persistence.
        obsolete_session = SessionStore()

        obsolete_session.update(
            original_session_data
        )

        obsolete_session.save()

        # Present the obsolete session to the application.
        self.client.cookies[
            settings.SESSION_COOKIE_NAME
        ] = obsolete_session.session_key

        # Database session existence must not be sufficient
        # to regain authenticated administrative access.
        self.assert_session_rejected(self.client)

        self.assertFalse(
            SessionStore().exists(
                obsolete_session.session_key
            )
        )

    def test_authentication_rejected_after_lifecycle_change(self):
        """
        A lifecycle transition during credential verification
        must invalidate the original authentication snapshot.
        """

        original_authenticate = (
            ModelBackend.authenticate
        )

        initial_generation = self.get_generation()

        def authenticate_then_change_status(
            backend,
            request,
            **credentials
        ):
            # Execute Django's genuine credential verification.
            user = original_authenticate(
                backend,
                request,
                **credentials
            )

            self.assertIsNotNone(user)

            # Simulate lifecycle operations occurring before
            # TaskFlow's final authentication state check.
            self.change_target_status(False)
            self.change_target_status(True)

            return user

        with patch.object(
            ModelBackend,
            "authenticate",
            new=authenticate_then_change_status,
        ):

            authenticated_user = (
                self.authenticate_target()
            )

        self.assertIsNone(authenticated_user)

        self.assertEqual(
            self.get_generation(),
            initial_generation + 2,
        )

    def test_delayed_login_preserves_original_generation(self):
        """
        A delayed login must retain its captured generation
        rather than silently receiving a newer generation.
        """

        authenticated_user = (
            self.authenticate_target()
        )

        self.assertIsNotNone(authenticated_user)

        original_generation = self.get_generation()

        self.assertEqual(
            authenticated_user._taskflow_session_generation,
            original_generation,
        )

        # Change account lifecycle state after successful
        # authentication but before session establishment.
        self.change_target_status(False)
        self.change_target_status(True)

        self.assertEqual(
            self.get_generation(),
            original_generation + 2,
        )

        # Establish the delayed session using Django's
        # native login function and the original user object.
        request = RequestFactory().post(
            resolve_url(settings.LOGIN_URL)
        )

        request.session = SessionStore()

        login(
            request,
            authenticated_user,
        )

        request.session.save()

        # The login signal must retain the old generation.
        self.assertEqual(
            request.session[SESSION_GENERATION_KEY],
            original_generation,
        )

        self.client.cookies[
            settings.SESSION_COOKIE_NAME
        ] = request.session.session_key

        self.assert_session_rejected(self.client)

    def test_missing_or_malformed_generation_is_rejected(self):
        """
        Reject authenticated sessions containing missing,
        invalid or incorrectly typed generation values.
        """

        invalid_generations = (
            None,
            True,
            False,
            "1",
            0,
            -1,
            1.0,
            [],
            {},
        )

        for invalid_generation in invalid_generations:

            with self.subTest(
                generation=invalid_generation
            ):

                client = Client()

                self.login_target(client)

                session = client.session

                if invalid_generation is None:

                    # Simulate a session issued without
                    # the required generation field.
                    session.pop(
                        SESSION_GENERATION_KEY,
                        None,
                    )

                else:

                    session[SESSION_GENERATION_KEY] = (
                        invalid_generation
                    )

                session.save()

                self.assert_session_rejected(client)

    def test_generation_increment_rolls_back_after_failure(self):
        """
        A failed lifecycle transaction must not persist
        its activation or session generation changes.
        """

        self.login_target(self.client)

        initial_generation = self.get_generation()

        with patch(
            "core.user_lifecycle_services._revoke_account_sessions",
            side_effect=RuntimeError(
                "Simulated session revocation failure."
            ),
        ):

            with self.assertRaises(RuntimeError):

                self.change_target_status(False)

        # Both account status and generation must roll back.
        self.target.refresh_from_db()

        self.assertTrue(
            self.target.is_active
        )

        self.assertEqual(
            self.get_generation(),
            initial_generation,
        )

        # The previously valid session must remain usable
        # because the lifecycle operation did not succeed.
        response = self.client.get(
            self.protected_url
        )

        self.assertEqual(
            response.status_code,
            200,
        )

    def test_missing_profile_prevents_authentication(self):
        """
        Correct credentials must not authenticate an
        account that lacks the required security profile.
        """

        self.assertIsNotNone(
            self.authenticate_target()
        )

        UserProfile.objects.filter(
            user_id=self.target.pk
        ).delete()

        self.assertIsNone(
            self.authenticate_target()
        )

        self.assertFalse(
            self.client.login(
                username=self.target.username,
                password=self.PASSWORD,
            )
        )

    def test_taskflow_login_endpoint_preserves_generation(self):
        """
        Verify that the actual TaskFlow login endpoint
        establishes a valid generation-aware session.
        """

        response = self.client.post(
            reverse("login"),
            {
                "username": self.target.username,
                "password": self.PASSWORD,
            },
        )

        # Preserve role-aware administrator redirection.
        self.assertRedirects(
            response,
            reverse("catalog_management:dashboard"),
            fetch_redirect_response=False,
        )

        self.assertEqual(
            self.client.session[SESSION_KEY],
            str(self.target.pk),
        )

        self.assertEqual(
            self.client.session[SESSION_GENERATION_KEY],
            self.get_generation(),
        )

        response = self.client.get(
            self.protected_url
        )

        self.assertEqual(response.status_code, 200)

    def test_password_change_preserves_only_current_session(self):
        """
        Preserve the current authenticated session after
        a password change while rejecting other sessions
        associated with the previous password hash.
        """

        current_client = Client()
        other_client = Client()

        # Establish two independent authenticated sessions.
        self.login_target(current_client)
        self.login_target(other_client)

        initial_generation = self.get_generation()

        original_session_key = (
            current_client.session.session_key
        )

        new_password = "K8!vR4#mZ9@qL2$x"

        # Exercise Django's actual password-change endpoint.
        response = current_client.post(
            reverse("password_change"),
            {
                "old_password": self.PASSWORD,
                "new_password1": new_password,
                "new_password2": new_password,
            },
        )

        self.assertRedirects(
            response,
            reverse("password_change_done"),
            fetch_redirect_response=False,
        )

        # Verify that the password was successfully changed.
        self.target.refresh_from_db()

        self.assertTrue(
            self.target.check_password(new_password)
        )

        self.assertFalse(
            self.target.check_password(self.PASSWORD)
        )

        # Password changes use Django's native password
        # hash invalidation rather than lifecycle increments.
        self.assertEqual(
            self.get_generation(),
            initial_generation,
        )

        # Django must rotate the current session key.
        self.assertNotEqual(
            current_client.session.session_key,
            original_session_key,
        )

        self.assertFalse(
            SessionStore().exists(original_session_key)
        )

        # The current session must retain its generation.
        self.assertEqual(
            current_client.session[SESSION_GENERATION_KEY],
            initial_generation,
        )

        response = current_client.get(
            self.protected_url
        )

        self.assertEqual(response.status_code, 200)

        # Other sessions must no longer authenticate.
        self.assert_session_rejected(other_client)

        # Verify that only the new password is accepted.
        fresh_client = Client()

        self.assertFalse(
            fresh_client.login(
                username=self.target.username,
                password=self.PASSWORD,
            )
        )

        self.assertTrue(
            fresh_client.login(
                username=self.target.username,
                password=new_password,
            )
        )

        self.assertEqual(
            fresh_client.session[SESSION_GENERATION_KEY],
            initial_generation,
        )

        self.assertEqual(
            fresh_client.get(
                self.protected_url
            ).status_code,
            200,
        )

    def test_logout_removes_generation_and_allows_fresh_login(self):
        """
        Logout must remove authentication data without
        preventing subsequent legitimate authentication.
        """

        self.login_target(self.client)

        initial_generation = self.get_generation()

        original_session_key = (
            self.client.session.session_key
        )

        # Django's logout endpoint requires a POST request.
        response = self.client.post(
            reverse("logout")
        )

        self.assertIn(
            response.status_code,
            (200, 302),
        )

        self.assertNotIn(
            SESSION_KEY,
            self.client.session,
        )

        self.assertNotIn(
            SESSION_GENERATION_KEY,
            self.client.session,
        )

        self.assertFalse(
            SessionStore().exists(original_session_key)
        )

        # The logged-out client must lose protected access.
        self.assert_session_rejected(self.client)

        # Ordinary logout does not advance the account's
        # lifecycle generation or revoke other sessions.
        self.assertEqual(
            self.get_generation(),
            initial_generation,
        )

        # Fresh credential-based authentication remains valid.
        self.login_target(self.client)

        self.assertEqual(
            self.client.session[SESSION_GENERATION_KEY],
            initial_generation,
        )

        self.assertEqual(
            self.client.get(
                self.protected_url
            ).status_code,
            200,
        )

    def test_builtin_admin_login_preserves_generation(self):
        """
        Django's retained administrator login must use
        the same generation-aware authentication backend.
        """

        admin_client = Client()

        response = admin_client.post(
            reverse("admin:login"),
            {
                "username": self.administrator.username,
                "password": self.PASSWORD,
                "next": reverse("admin:index"),
            },
        )

        self.assertRedirects(
            response,
            reverse("admin:index"),
            fetch_redirect_response=False,
        )

        self.assertEqual(
            admin_client.session[SESSION_KEY],
            str(self.administrator.pk),
        )

        administrator_generation = (
            UserProfile.objects.values_list(
                "session_generation",
                flat=True,
            ).get(
                user_id=self.administrator.pk
            )
        )

        self.assertEqual(
            admin_client.session[SESSION_GENERATION_KEY],
            administrator_generation,
        )

        # Built-in administration remains accessible,
        # although alternative User and Group CRUD
        # endpoints have been intentionally removed.
        self.assertEqual(
            admin_client.get(
                reverse("admin:index")
            ).status_code,
            200,
        )

        # The same session must also provide access
        # to TaskFlow's custom administration interface.
        self.assertEqual(
            admin_client.get(
                self.protected_url
            ).status_code,
            200,
        )

    def test_async_authentication_enforces_session_generation(self):
        """
        Django's asynchronous authentication interface
        must enforce the same account lifecycle policy.
        """

        initial_generation = self.get_generation()

        authenticated_user = async_to_sync(
            aauthenticate
        )(
            username=self.target.username,
            password=self.PASSWORD,
        )

        self.assertIsNotNone(authenticated_user)

        self.assertEqual(
            authenticated_user.pk,
            self.target.pk,
        )

        self.assertEqual(
            authenticated_user._taskflow_session_generation,
            initial_generation,
        )

        # Asynchronous authentication must reject
        # deactivated accounts.
        self.change_target_status(False)

        authenticated_user = async_to_sync(
            aauthenticate
        )(
            username=self.target.username,
            password=self.PASSWORD,
        )

        self.assertIsNone(authenticated_user)

        # Fresh authentication after reactivation must
        # capture the newly advanced generation.
        self.change_target_status(True)

        authenticated_user = async_to_sync(
            aauthenticate
        )(
            username=self.target.username,
            password=self.PASSWORD,
        )

        self.assertIsNotNone(authenticated_user)

        self.assertEqual(
            authenticated_user._taskflow_session_generation,
            initial_generation + 2,
        )