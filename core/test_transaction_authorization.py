
"""
Regression tests for transaction-level administrator authorization.

Verify that sensitive account operations reject stale
administrator permissions and deactivated reviewer accounts.
"""

from contextlib import contextmanager
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.core.exceptions import PermissionDenied
from django.test import TestCase
from django.urls import reverse

from .account_identity import account_identity_transaction
from .models import StudentRegistrationRequest, UserProfile
from .registration_services import (
    approve_student_registration,
    reject_student_registration,
)


class TransactionAuthorizationTests(TestCase):
    """
    Verify current administrator authorization before
    sensitive account and registration operations.
    """

    @classmethod
    def setUpTestData(cls):
        """
        Create isolated administrator and registration
        fixtures for the security regression tests.
        """

        User = get_user_model()

        cls.administrator = User.objects.create_user(
            username="transaction_admin",
            first_name="Transaction",
            last_name="Administrator",
            email="transaction.admin@example.com",
            is_active=True,
        )

        cls.administrator.profile.role = (
            UserProfile.Role.ADMIN
        )

        cls.administrator.profile.save(
            update_fields=["role"]
        )

        cls.application = (
            StudentRegistrationRequest.objects.create(
                username="transaction_applicant",
                first_name="Transaction",
                last_name="Applicant",
                email="transaction.applicant@example.com",
                password_hash=make_password(
                    "TransactionApplicant!123"
                ),
                status=(
                    StudentRegistrationRequest.Status.PENDING
                ),
            )
        )

    def setUp(self):
        """
        Authenticate the administrator before each test.
        """

        self.client.force_login(self.administrator)

        self.creation_url = reverse(
            "user_management:user_create"
        )

        # Valid account creation data ensures that rejection
        # is caused by authorization rather than form errors.
        self.creation_data = {
            "username": "transaction_new_user",
            "first_name": "Transaction",
            "last_name": "User",
            "email": "transaction.new@example.com",
            "password1": "TransactionNewUser!123",
            "password2": "TransactionNewUser!123",
        }

    def revoke_administrator_role(self):
        """
        Revoke the stored application role without updating
        the existing Python administrator object.
        """

        UserProfile.objects.filter(
            user_id=self.administrator.pk
        ).update(
            role=UserProfile.Role.REGULAR
        )

    def deactivate_administrator(self):
        """
        Change the stored activation status while leaving
        the existing Python administrator object unchanged.
        """

        User = get_user_model()

        User.objects.filter(
            pk=self.administrator.pk
        ).update(
            is_active=False
        )

    def assert_account_creation_denied(self, revoke_access):
        """
        Simulate an authorization change after the initial
        view authorization but before acquiring the real
        account identity transaction lock.
        """

        User = get_user_model()

        initial_user_count = User.objects.count()

        @contextmanager
        def transaction_with_revoked_access():

            # Simulate another administrative operation
            # changing authorization before lock acquisition.
            revoke_access()

            # Preserve the actual production transaction
            # implementation rather than mocking its logic.
            with account_identity_transaction():
                yield

        with patch(
            "core.user_management_views.account_identity_transaction",
            new=transaction_with_revoked_access,
        ):

            response = self.client.post(
                self.creation_url,
                data=self.creation_data,
            )

        # The protected operation must be rejected.
        self.assertEqual(response.status_code, 403)

        # No account may be created using stale authorization.
        self.assertFalse(
            User.objects.filter(
                username=self.creation_data["username"]
            ).exists()
        )

        self.assertEqual(
            User.objects.count(),
            initial_user_count,
        )

        # No orphan profile may be left behind.
        self.assertFalse(
            UserProfile.objects.filter(
                user__username=self.creation_data["username"]
            ).exists()
        )

    def assert_registration_operation_denied(
        self,
        operation,
        revoke_access,
    ):
        """
        Verify that registration services independently
        reject reviewers whose stored authorization changed.
        """

        User = get_user_model()

        initial_user_count = User.objects.count()
        original_password_hash = self.application.password_hash

        # Retrieve the reviewer before changing authorization.
        # This intentionally produces a stale Python object.
        stale_reviewer = User.objects.select_related(
            "profile"
        ).get(
            pk=self.administrator.pk
        )

        self.assertTrue(stale_reviewer.is_active)

        self.assertEqual(
            stale_reviewer.profile.role,
            UserProfile.Role.ADMIN,
        )

        # Change the current database authorization.
        revoke_access()

        # Confirm that the supplied object still contains
        # the previous authorization information.
        self.assertTrue(stale_reviewer.is_active)

        self.assertEqual(
            stale_reviewer.profile.role,
            UserProfile.Role.ADMIN,
        )

        # The service must reject the stale reviewer.
        with self.assertRaises(PermissionDenied):

            operation(
                application_id=self.application.pk,
                reviewer=stale_reviewer,
            )

        # Verify that no registration decision was recorded.
        self.application.refresh_from_db()

        self.assertEqual(
            self.application.status,
            StudentRegistrationRequest.Status.PENDING,
        )

        self.assertIsNone(self.application.reviewed_by)
        self.assertIsNone(self.application.reviewed_at)

        # The pending application must retain its password hash.
        self.assertEqual(
            self.application.password_hash,
            original_password_hash,
        )

        # Unauthorized approval must never create an account.
        self.assertFalse(
            User.objects.filter(
                username=self.application.username
            ).exists()
        )

        self.assertEqual(
            User.objects.count(),
            initial_user_count,
        )

    def test_account_creation_denied_after_role_revocation(self):
        """
        A revoked Administrator role must prevent account
        creation even after initial request authorization.
        """

        self.assert_account_creation_denied(
            self.revoke_administrator_role
        )

        self.administrator.profile.refresh_from_db()

        self.assertEqual(
            self.administrator.profile.role,
            UserProfile.Role.REGULAR,
        )

    def test_account_creation_denied_after_deactivation(self):
        """
        An administrator deactivated during request
        processing must not create another account.
        """

        self.assert_account_creation_denied(
            self.deactivate_administrator
        )

        self.administrator.refresh_from_db()

        self.assertFalse(self.administrator.is_active)

    def test_registration_approval_denied_after_role_revocation(self):
        """
        A reviewer with a revoked Administrator role
        must not approve a student application.
        """

        self.assert_registration_operation_denied(
            approve_student_registration,
            self.revoke_administrator_role,
        )

    def test_registration_approval_denied_after_deactivation(self):
        """
        A deactivated administrator must not approve
        an application using a stale account object.
        """

        self.assert_registration_operation_denied(
            approve_student_registration,
            self.deactivate_administrator,
        )

    def test_registration_rejection_denied_after_role_revocation(self):
        """
        A reviewer with a revoked Administrator role
        must not reject a student application.
        """

        self.assert_registration_operation_denied(
            reject_student_registration,
            self.revoke_administrator_role,
        )

    def test_registration_rejection_denied_after_deactivation(self):
        """
        A deactivated administrator must not reject
        an application using a stale account object.
        """

        self.assert_registration_operation_denied(
            reject_student_registration,
            self.deactivate_administrator,
        )