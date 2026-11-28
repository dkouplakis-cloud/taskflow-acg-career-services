from datetime import timedelta
from unittest.mock import patch
from django.urls import reverse
from django.db import OperationalError
from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.models import AnonymousUser, Group
from django.contrib.sessions.models import Session
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError
from django.db.models.deletion import ProtectedError
from django.test import Client, TestCase
from django.utils import timezone

from catalog.models import (
    CatalogActivity,
    CatalogItem,
    CatalogRating,
    Category,
    Order,
)

from projects.models import Project, ProjectAccess
from projects.permissions import visible_projects_for_user
from tasks.models import Task

from core.models import (
    AccountIdentityLock,
    StudentRegistrationRequest,
    UserProfile,
)

from core.permissions import can_access_workspace

from core.user_lifecycle_services import (
    can_delete_account,
    can_manage_account_status,
    change_account_status,
    delete_account,
    get_account_deletion_blockers,
    DEACTIVATE_ACCOUNT,
    REACTIVATE_ACCOUNT,
    DELETE_ACCOUNT,
    AccountLifecycleStateChangedError,
    create_account_lifecycle_token,
    get_account_lifecycle_state,
)

from core.user_workspace_services import (
    get_workspace_memberships,
)


class UserLifecycleTests(TestCase):
    """
    Verify administrative account lifecycle operations,
    authorization restrictions and business-record integrity.
    """

    PASSWORD = "Forest!Silver84Ocean"

    @classmethod
    def setUpTestData(cls):
        User = get_user_model()

        # Create an administrator with full authority.
        cls.super_admin = User.objects.create_superuser(
            username="lifecycle_super_admin",
            email="lifecycle.superadmin@example.com",
            password=cls.PASSWORD
        )

        cls.super_admin.profile.role = (
            UserProfile.Role.ADMIN
        )

        cls.super_admin.profile.save(
            update_fields=["role"]
        )

        # Create an ordinary application administrator.
        cls.admin = User.objects.create_user(
            username="lifecycle_admin",
            email="lifecycle.admin@example.com",
            password=cls.PASSWORD
        )

        cls.admin.profile.role = UserProfile.Role.ADMIN

        cls.admin.profile.save(
            update_fields=["role"]
        )

        # Create a regular account for lifecycle testing.
        cls.student = User.objects.create_user(
            username="lifecycle_student",
            email="lifecycle.student@example.com",
            password=cls.PASSWORD
        )

        # Create a protected Django staff account.
        cls.staff_account = User.objects.create_user(
            username="lifecycle_staff",
            email="lifecycle.staff@example.com",
            password=cls.PASSWORD,
            is_staff=True
        )

        # Create workspace and unrelated groups.
        cls.assistant_group, _ = (
            Group.objects.get_or_create(
                name="Career Services Student Assistants"
            )
        )

        cls.unrelated_group = Group.objects.create(
            name="Lifecycle Unrelated Group"
        )

        # Create a project owned by another account.
        cls.project = Project.objects.create(
            owner=cls.super_admin,
            name="Lifecycle Protected Project"
        )

        # Create catalogue fixtures for historical
        # records and personal activity testing.
        cls.category = Category.objects.create(
            name="Lifecycle Test Category",
            slug="lifecycle-test-category"
        )

        cls.item = CatalogItem.objects.create(
            name="Lifecycle Test Workshop",
            slug="lifecycle-test-workshop",
            description="Catalogue lifecycle test item.",
            category=cls.category,
            image="catalog/items/lifecycle-test.jpg"
        )

    def assign_workspace_access(self):
        """Create scoped workspace authorization."""

        self.student.groups.add(
            self.assistant_group
        )

        return ProjectAccess.objects.create(
            user=self.student,
            project=self.project,
            access_level=(
                ProjectAccess.AccessLevel.CONTRIBUTOR
            )
        )

    def change_student_status(self, is_active):
        """Change the target account's activation status."""

        return change_account_status(
            administrator=self.super_admin,
            account_id=self.student.pk,
            is_active=is_active
        )

    def delete_student(self):
        """Invoke the protected permanent deletion service."""

        return delete_account(
            administrator=self.super_admin,
            account_id=self.student.pk
        )

    def create_authenticated_session(self, account):
        """Create an isolated database-backed session."""

        client = Client()

        client.force_login(account)

        session_key = client.session.session_key

        self.assertTrue(session_key)

        self.assertTrue(
            Session.objects.filter(
                session_key=session_key
            ).exists()
        )

        return session_key

    def assert_deletion_blocked(self, expected_message):
        """Verify rejection without account modifications."""

        original_revision = (
            AccountIdentityLock.objects.get(pk=1).revision
        )

        original_memberships = (
            get_workspace_memberships(self.student)
        )

        with self.assertRaises(ValidationError) as error:

            self.delete_student()

        self.assertIn(
            expected_message,
            " ".join(error.exception.messages).lower()
        )

        self.student.refresh_from_db()

        self.assertEqual(
            get_workspace_memberships(self.student),
            original_memberships
        )

        self.assertEqual(
            AccountIdentityLock.objects.get(pk=1).revision,
            original_revision
        )

    def test_account_status_authorization_policy(self):
        # Verify the centralized administrative policy.
        scenarios = (
            (self.super_admin, self.student, True),
            (self.admin, self.student, True),
            (self.super_admin, self.admin, True),
            (self.super_admin, self.staff_account, True),
            (self.admin, self.super_admin, False),
            (self.admin, self.staff_account, False),
            (self.admin, self.admin, False),
            (self.super_admin, self.super_admin, False),
            (self.student, self.admin, False),
            (AnonymousUser(), self.student, False),
        )

        for actor, target, expected in scenarios:

            with self.subTest(
                actor=actor,
                target=target
            ):

                self.assertEqual(
                    can_manage_account_status(
                        actor,
                        target
                    ),
                    expected
                )

    def test_service_rechecks_current_administrator_authority(self):
        # A previously authorized administrator must
        # not retain authority after database demotion.
        UserProfile.objects.filter(
            user=self.super_admin
        ).update(
            role=UserProfile.Role.REGULAR
        )

        with self.assertRaises(PermissionDenied):

            self.change_student_status(False)

        with self.assertRaises(PermissionDenied):

            self.delete_student()

        self.student.refresh_from_db()

        self.assertTrue(self.student.is_active)

    def test_unauthorized_status_changes_are_rejected(self):
        # Prevent self-deactivation and unauthorized
        # changes to protected or privileged accounts.
        scenarios = (
            (self.admin, self.admin),
            (self.super_admin, self.super_admin),
            (self.admin, self.super_admin),
            (self.admin, self.staff_account),
            (self.student, self.admin),
            (AnonymousUser(), self.student),
        )

        for actor, target in scenarios:

            with self.subTest(
                actor=actor,
                target=target
            ):

                with self.assertRaises(PermissionDenied):

                    change_account_status(
                        administrator=actor,
                        account_id=target.pk,
                        is_active=False
                    )

                target.refresh_from_db()

                self.assertTrue(target.is_active)

    def test_invalid_and_unchanged_status_values_are_rejected(self):
        # Reject malformed values and redundant transitions.
        original_revision = (
            AccountIdentityLock.objects.get(pk=1).revision
        )

        for invalid_value in (
            None,
            "false",
            "true",
            0,
            1,
            True,
        ):

            with self.subTest(value=invalid_value):

                with self.assertRaises(ValidationError):

                    self.change_student_status(
                        invalid_value
                    )

        self.student.refresh_from_db()

        self.assertTrue(self.student.is_active)

        self.assertEqual(
            AccountIdentityLock.objects.get(pk=1).revision,
            original_revision
        )

    def test_deactivation_preserves_business_records(self):
        # Establish account permissions and historical data.
        self.assign_workspace_access()

        self.student.groups.add(
            self.unrelated_group
        )

        self.student.profile.role = UserProfile.Role.POWER
        self.student.profile.bio = "Preserved profile biography."

        self.student.profile.save(
            update_fields=["role", "bio"]
        )

        original_password = self.student.password

        owned_project = Project.objects.create(
            owner=self.student,
            name="Preserved Owned Project"
        )

        task = Task.objects.create(
            project=owned_project,
            name="Preserved Task",
            due_date=(
                timezone.localdate()
                + timedelta(days=7)
            )
        )

        order = Order.objects.create(
            user=self.student
        )

        rating = CatalogRating.objects.create(
            user=self.student,
            item=self.item,
            score=5
        )

        activity = CatalogActivity.objects.create(
            user=self.student,
            item=self.item,
            activity_type=CatalogActivity.ActivityType.VIEW
        )

        self.change_student_status(False)

        self.student.refresh_from_db()
        self.student.profile.refresh_from_db()

        # Authentication and internal authorization
        # must be disabled.
        self.assertFalse(self.student.is_active)

        self.assertFalse(
            can_access_workspace(self.student)
        )

        self.assertFalse(
            visible_projects_for_user(
                self.student
            ).exists()
        )

        self.assertEqual(
            get_workspace_memberships(self.student),
            ()
        )

        self.assertFalse(
            ProjectAccess.objects.filter(
                user=self.student
            ).exists()
        )

        # Preserve unrelated permissions and identity.
        self.assertTrue(
            self.student.groups.filter(
                pk=self.unrelated_group.pk
            ).exists()
        )

        self.assertEqual(
            self.student.profile.role,
            UserProfile.Role.POWER
        )

        self.assertEqual(
            self.student.profile.bio,
            "Preserved profile biography."
        )

        self.assertEqual(
            self.student.password,
            original_password
        )

        self.assertFalse(self.student.is_staff)
        self.assertFalse(self.student.is_superuser)

        # Verify that historical business records survive.
        owned_project.refresh_from_db()
        task.refresh_from_db()
        order.refresh_from_db()
        rating.refresh_from_db()
        activity.refresh_from_db()

        self.assertEqual(
            owned_project.owner_id,
            self.student.pk
        )

        self.assertEqual(
            task.project_id,
            owned_project.pk
        )

        self.assertEqual(
            order.user_id,
            self.student.pk
        )

        self.assertEqual(
            rating.user_id,
            self.student.pk
        )

        self.assertEqual(
            activity.user_id,
            self.student.pk
        )

    def test_deactivation_revokes_only_target_sessions(self):
        # Establish multiple sessions for the target,
        # another account and an anonymous visitor.
        first_session = (
            self.create_authenticated_session(
                self.student
            )
        )

        second_session = (
            self.create_authenticated_session(
                self.student
            )
        )

        other_session = (
            self.create_authenticated_session(
                self.admin
            )
        )

        anonymous_client = Client()

        anonymous_session = anonymous_client.session
        anonymous_session["test_value"] = "preserved"
        anonymous_session.save()

        anonymous_key = anonymous_session.session_key

        self.assertIsNotNone(
            authenticate(
                username=self.student.username,
                password=self.PASSWORD
            )
        )

        self.change_student_status(False)

        # Existing target sessions must be removed.
        self.assertFalse(
            Session.objects.filter(
                session_key__in=[
                    first_session,
                    second_session,
                ]
            ).exists()
        )

        # Unrelated sessions must remain intact.
        self.assertTrue(
            Session.objects.filter(
                session_key=other_session
            ).exists()
        )

        self.assertTrue(
            Session.objects.filter(
                session_key=anonymous_key
            ).exists()
        )

        # Disabled accounts must not authenticate.
        self.assertIsNone(
            authenticate(
                username=self.student.username,
                password=self.PASSWORD
            )
        )

    def test_reactivation_does_not_restore_workspace_access(self):
        # Deactivate an account with existing access.
        self.assign_workspace_access()

        old_session = (
            self.create_authenticated_session(
                self.student
            )
        )

        self.change_student_status(False)

        self.student.refresh_from_db()

        # Simulate obsolete authorization records
        # introduced while the account was inactive.
        self.assign_workspace_access()

        stale_session = (
            self.create_authenticated_session(
                self.student
            )
        )

        self.change_student_status(True)

        self.student.refresh_from_db()

        self.assertTrue(self.student.is_active)

        self.assertEqual(
            get_workspace_memberships(self.student),
            ()
        )

        self.assertFalse(
            can_access_workspace(self.student)
        )

        self.assertFalse(
            ProjectAccess.objects.filter(
                user=self.student
            ).exists()
        )

        self.assertFalse(
            Session.objects.filter(
                session_key__in=[
                    old_session,
                    stale_session,
                ]
            ).exists()
        )

        # Reactivated accounts may authenticate again
        # but must establish a new session.
        self.assertIsNotNone(
            authenticate(
                username=self.student.username,
                password=self.PASSWORD
            )
        )

    def test_status_change_rolls_back_after_database_failure(self):
        # Establish records that would be modified
        # during account deactivation.
        grant = self.assign_workspace_access()

        session_key = (
            self.create_authenticated_session(
                self.student
            )
        )

        original_revision = (
            AccountIdentityLock.objects.get(pk=1).revision
        )

        from core.user_lifecycle_services import (
            _revoke_account_sessions,
        )

        def revoke_then_fail(account):
            """Simulate failure after session deletion."""

            _revoke_account_sessions(account)

            raise IntegrityError(
                "Simulated lifecycle database failure."
            )

        with patch(
            "core.user_lifecycle_services."
            "_revoke_account_sessions",
            side_effect=revoke_then_fail
        ):

            with self.assertRaises(IntegrityError):

                self.change_student_status(False)

        # Every operation must have been rolled back.
        self.student.refresh_from_db()
        grant.refresh_from_db()

        self.assertTrue(self.student.is_active)

        self.assertEqual(
            get_workspace_memberships(self.student),
            ("Career Services Student Assistants",)
        )

        self.assertEqual(
            grant.user_id,
            self.student.pk
        )

        self.assertTrue(
            Session.objects.filter(
                session_key=session_key
            ).exists()
        )

        self.assertEqual(
            AccountIdentityLock.objects.get(pk=1).revision,
            original_revision
        )

    def test_permanent_deletion_requires_superuser_administrator(self):
        # Ordinary administrators and regular users
        # cannot invoke permanent account deletion.
        self.change_student_status(False)

        self.student.refresh_from_db()

        self.assertTrue(
            can_delete_account(
                self.super_admin,
                self.student
            )
        )

        self.assertFalse(
            can_delete_account(
                self.admin,
                self.student
            )
        )

        scenarios = (
            (self.admin, self.student),
            (self.student, self.admin),
            (self.super_admin, self.super_admin),
            (AnonymousUser(), self.student),
        )

        for actor, target in scenarios:

            with self.subTest(
                actor=actor,
                target=target
            ):

                with self.assertRaises(PermissionDenied):

                    delete_account(
                        administrator=actor,
                        account_id=target.pk
                    )

                self.assertTrue(
                    get_user_model().objects.filter(
                        pk=target.pk
                    ).exists()
                )

    def test_active_account_cannot_be_permanently_deleted(self):
        # Permanent deletion requires prior deactivation.
        self.assert_deletion_blocked(
            "must be deactivated"
        )

        self.assertTrue(self.student.is_active)

    def test_account_with_owned_projects_cannot_be_deleted(self):
        # Protect organizational projects and their tasks.
        owned_project = Project.objects.create(
            owner=self.student,
            name="Deletion Protected Project"
        )

        task = Task.objects.create(
            project=owned_project,
            name="Deletion Protected Task",
            due_date=(
                timezone.localdate()
                + timedelta(days=7)
            )
        )

        self.change_student_status(False)

        self.student.refresh_from_db()

        self.assert_deletion_blocked(
            "owns existing projects"
        )

        owned_project.refresh_from_db()
        task.refresh_from_db()

        self.assertEqual(
            owned_project.owner_id,
            self.student.pk
        )

        self.assertEqual(
            task.project_id,
            owned_project.pk
        )

    def test_account_with_historical_orders_cannot_be_deleted(self):
        # Protect catalogue transaction history.
        order = Order.objects.create(
            user=self.student
        )

        self.change_student_status(False)

        self.student.refresh_from_db()

        self.assert_deletion_blocked(
            "historical orders"
        )

        order.refresh_from_db()

        self.assertEqual(
            order.user_id,
            self.student.pk
        )

    def test_account_with_administrative_logs_cannot_be_deleted(self):
        # Preserve administrative accountability.
        log_entry = LogEntry.objects.create(
            user=self.student,
            action_flag=CHANGE,
            object_repr="Historical administrative operation"
        )

        self.change_student_status(False)

        self.student.refresh_from_db()

        self.assert_deletion_blocked(
            "administrative log"
        )

        log_entry.refresh_from_db()

        self.assertEqual(
            log_entry.user_id,
            self.student.pk
        )

    def test_registration_reviewer_account_cannot_be_deleted(self):
        # Preserve the identity of registration reviewers.
        application = (
            StudentRegistrationRequest.objects.create(
                username="lifecycle_registration",
                first_name="Lifecycle",
                last_name="Applicant",
                email="lifecycle.applicant@example.com",
                password_hash="",
                status=(
                    StudentRegistrationRequest.Status.APPROVED
                ),
                reviewed_by=self.student,
                reviewed_at=timezone.now()
            )
        )

        self.change_student_status(False)

        self.student.refresh_from_db()

        self.assert_deletion_blocked(
            "reviewed student registration applications"
        )

        application.refresh_from_db()

        self.assertEqual(
            application.reviewed_by_id,
            self.student.pk
        )

    def test_eligible_inactive_account_is_deleted_safely(self):
        # Create personal data that may be removed
        # when an eligible account is deleted.
        User = get_user_model()

        account_id = self.student.pk
        username = self.student.username

        profile_id = self.student.profile.pk

        rating = CatalogRating.objects.create(
            user=self.student,
            item=self.item,
            score=4
        )

        activity = CatalogActivity.objects.create(
            user=self.student,
            item=self.item,
            activity_type=CatalogActivity.ActivityType.VIEW
        )

        self.change_student_status(False)

        self.student.refresh_from_db()

        # Simulate remaining obsolete authorization.
        grant = self.assign_workspace_access()

        self.student.groups.add(
            self.unrelated_group
        )

        session_key = (
            self.create_authenticated_session(
                self.student
            )
        )

        self.assertEqual(
            get_account_deletion_blockers(
                self.student
            ),
            ()
        )

        deleted_username = self.delete_student()

        self.assertEqual(
            deleted_username,
            username
        )

        # Verify account and personal-data removal.
        self.assertFalse(
            User.objects.filter(
                pk=account_id
            ).exists()
        )

        self.assertFalse(
            UserProfile.objects.filter(
                pk=profile_id
            ).exists()
        )

        self.assertFalse(
            CatalogRating.objects.filter(
                pk=rating.pk
            ).exists()
        )

        self.assertFalse(
            CatalogActivity.objects.filter(
                pk=activity.pk
            ).exists()
        )

        self.assertFalse(
            ProjectAccess.objects.filter(
                pk=grant.pk
            ).exists()
        )

        self.assertFalse(
            Session.objects.filter(
                session_key=session_key
            ).exists()
        )

        # Unrelated organizational records must survive.
        self.project.refresh_from_db()
        self.item.refresh_from_db()
        self.admin.refresh_from_db()
        self.super_admin.refresh_from_db()
        self.unrelated_group.refresh_from_db()

        self.assertEqual(
            self.project.owner_id,
            self.super_admin.pk
        )

    def test_permanent_deletion_rolls_back_after_failure(self):
        # Prepare an eligible inactive account with
        # obsolete authorization and personal records.
        User = get_user_model()

        account_id = self.student.pk

        self.change_student_status(False)

        self.student.refresh_from_db()

        grant = self.assign_workspace_access()

        session_key = (
            self.create_authenticated_session(
                self.student
            )
        )

        rating = CatalogRating.objects.create(
            user=self.student,
            item=self.item,
            score=5
        )

        original_revision = (
            AccountIdentityLock.objects.get(pk=1).revision
        )

        original_delete = User.delete

        def delete_then_fail(instance, *args, **kwargs):
            """Simulate failure after account deletion."""

            original_delete(
                instance,
                *args,
                **kwargs
            )

            raise IntegrityError(
                "Simulated account deletion failure."
            )

        # Verify rollback following actual ORM deletion.
        with patch.object(
            User,
            "delete",
            autospec=True,
            side_effect=delete_then_fail
        ):

            with self.assertRaises(IntegrityError):

                self.delete_student()

        # Also verify controlled handling of an
        # unexpected protected relationship.
        with patch.object(
            User,
            "delete",
            autospec=True,
            side_effect=ProtectedError(
                "Simulated protected dependency.",
                []
            )
        ):

            with self.assertRaises(ValidationError):

                self.delete_student()

        # Both failed operations must preserve all data.
        self.assertTrue(
            User.objects.filter(
                pk=account_id
            ).exists()
        )

        self.student.refresh_from_db()
        grant.refresh_from_db()
        rating.refresh_from_db()

        self.assertFalse(self.student.is_active)

        self.assertTrue(
            UserProfile.objects.filter(
                user_id=account_id
            ).exists()
        )

        self.assertEqual(
            get_workspace_memberships(self.student),
            ("Career Services Student Assistants",)
        )

        self.assertTrue(
            Session.objects.filter(
                session_key=session_key
            ).exists()
        )

        self.assertEqual(
            AccountIdentityLock.objects.get(pk=1).revision,
            original_revision
        )

    def get_lifecycle_token(self, action):
        """Generate a signed confirmation for the target."""

        self.student.refresh_from_db()

        state = get_account_lifecycle_state(
            self.student,
            action
        )

        return create_account_lifecycle_token(
            administrator=self.super_admin,
            account=self.student,
            action=action,
            state=state
        )

    def test_valid_lifecycle_confirmations_are_accepted(self):
        # Deactivation requires its corresponding token.
        token = self.get_lifecycle_token(
            DEACTIVATE_ACCOUNT
        )

        change_account_status(
            administrator=self.super_admin,
            account_id=self.student.pk,
            is_active=False,
            expected_state_token=token
        )

        self.student.refresh_from_db()

        self.assertFalse(self.student.is_active)

        # Reactivation requires a newly reviewed state.
        token = self.get_lifecycle_token(
            REACTIVATE_ACCOUNT
        )

        change_account_status(
            administrator=self.super_admin,
            account_id=self.student.pk,
            is_active=True,
            expected_state_token=token
        )

        self.student.refresh_from_db()

        self.assertTrue(self.student.is_active)

        # Prepare an eligible inactive account.
        self.change_student_status(False)

        token = self.get_lifecycle_token(
            DELETE_ACCOUNT
        )

        account_id = self.student.pk

        delete_account(
            administrator=self.super_admin,
            account_id=account_id,
            expected_state_token=token
        )

        self.assertFalse(
            get_user_model().objects.filter(
                pk=account_id
            ).exists()
        )

    def test_lifecycle_tokens_are_operation_bound(self):
        # A reactivation token cannot authorize deletion.
        self.change_student_status(False)

        token = self.get_lifecycle_token(
            REACTIVATE_ACCOUNT
        )

        original_revision = (
            AccountIdentityLock.objects.get(pk=1).revision
        )

        with self.assertRaises(
            AccountLifecycleStateChangedError
        ):

            delete_account(
                administrator=self.super_admin,
                account_id=self.student.pk,
                expected_state_token=token
            )

        self.student.refresh_from_db()

        self.assertFalse(self.student.is_active)

        self.assertEqual(
            AccountIdentityLock.objects.get(pk=1).revision,
            original_revision
        )

    def test_lifecycle_tokens_are_identity_bound(self):
        # Tokens cannot be transferred between
        # administrators or target accounts.
        token = self.get_lifecycle_token(
            DEACTIVATE_ACCOUNT
        )

        scenarios = (
            (self.admin, self.student),
            (self.super_admin, self.staff_account),
        )

        for actor, target in scenarios:

            with self.subTest(
                actor=actor.username,
                target=target.username
            ):

                with self.assertRaises(
                    AccountLifecycleStateChangedError
                ):

                    change_account_status(
                        administrator=actor,
                        account_id=target.pk,
                        is_active=False,
                        expected_state_token=token
                    )

                target.refresh_from_db()

                self.assertTrue(target.is_active)

    def test_stale_lifecycle_confirmations_are_rejected(self):
        # Changes to workspace authorization invalidate
        # a previously reviewed account confirmation.
        token = self.get_lifecycle_token(
            DEACTIVATE_ACCOUNT
        )

        grant = self.assign_workspace_access()

        with self.assertRaises(
            AccountLifecycleStateChangedError
        ):

            change_account_status(
                administrator=self.super_admin,
                account_id=self.student.pk,
                is_active=False,
                expected_state_token=token
            )

        self.student.refresh_from_db()
        grant.refresh_from_db()

        self.assertTrue(self.student.is_active)

        # Changes to activation status also invalidate
        # the previous confirmation.
        token = self.get_lifecycle_token(
            DEACTIVATE_ACCOUNT
        )

        self.change_student_status(False)

        with self.assertRaises(
            AccountLifecycleStateChangedError
        ):

            change_account_status(
                administrator=self.super_admin,
                account_id=self.student.pk,
                is_active=False,
                expected_state_token=token
            )

        # A changed deletion dependency must invalidate
        # permanent deletion confirmation.
        token = self.get_lifecycle_token(
            DELETE_ACCOUNT
        )

        rating = CatalogRating.objects.create(
            user=self.student,
            item=self.item,
            score=5
        )

        with self.assertRaises(
            AccountLifecycleStateChangedError
        ):

            delete_account(
                administrator=self.super_admin,
                account_id=self.student.pk,
                expected_state_token=token
            )

        self.student.refresh_from_db()
        rating.refresh_from_db()

        self.assertFalse(self.student.is_active)

        self.assertEqual(
            rating.user_id,
            self.student.pk
        )

    def test_invalid_and_expired_lifecycle_tokens_are_rejected(self):
        # Reject tokens whose signatures were manipulated.
        token = self.get_lifecycle_token(
            DEACTIVATE_ACCOUNT
        )

        with self.assertRaises(
            AccountLifecycleStateChangedError
        ):

            change_account_status(
                administrator=self.super_admin,
                account_id=self.student.pk,
                is_active=False,
                expected_state_token=token + "invalid"
            )

        # Simulate expiration without waiting or
        # modifying the operating system clock.
        with patch(
            "core.user_lifecycle_services."
            "LIFECYCLE_STATE_MAX_AGE",
            -1
        ):

            with self.assertRaises(
                AccountLifecycleStateChangedError
            ):

                change_account_status(
                    administrator=self.super_admin,
                    account_id=self.student.pk,
                    is_active=False,
                    expected_state_token=token
                )

        self.student.refresh_from_db()

        self.assertTrue(self.student.is_active)

    def lifecycle_url(self, action, account=None):
        """Return the namespaced lifecycle operation URL."""

        account = account or self.student

        return reverse(
            "user_management:user_lifecycle",
            kwargs={
                "pk": account.pk,
                "action": action,
            }
        )

    def detail_url(self, account=None):
        """Return the selected account's details URL."""

        account = account or self.student

        return reverse(
            "user_management:user_detail",
            kwargs={"pk": account.pk}
        )

    def get_endpoint_token(self, action, account=None):
        """Retrieve the signed confirmation through GET."""

        response = self.client.get(
            self.lifecycle_url(action, account)
        )

        self.assertEqual(response.status_code, 200)

        token = response.context["form"]["state_token"].value()

        self.assertTrue(token)

        return token

    def lifecycle_post_data(self, token, **overrides):
        """Construct valid confirmation submission data."""

        data = {
            "state_token": token,
            "confirm_change": "on",
            "confirmation_username": self.student.username,
        }

        data.update(overrides)

        return data

    def test_lifecycle_get_displays_confirmation_without_mutation(self):
        # GET requests may display confirmation information
        # but must never modify account authorization.
        self.assign_workspace_access()

        self.client.force_login(self.super_admin)

        original_revision = (
            AccountIdentityLock.objects.get(pk=1).revision
        )

        response = self.client.get(
            self.lifecycle_url(DEACTIVATE_ACCOUNT)
        )

        self.assertEqual(response.status_code, 200)

        self.assertTemplateUsed(
            response,
            "user_management/user_lifecycle.html"
        )

        self.assertTrue(
            response.context["can_perform_operation"]
        )

        form = response.context["form"]

        self.assertTrue(form["state_token"].value())

        self.assertTrue(
            form.fields["confirm_change"].required
        )

        self.assertNotIn(
            "confirmation_username",
            form.fields
        )

        self.assertContains(
            response,
            'name="state_token"'
        )

        self.assertContains(
            response,
            'name="csrfmiddlewaretoken"'
        )

        self.student.refresh_from_db()

        self.assertTrue(self.student.is_active)

        self.assertTrue(
            can_access_workspace(self.student)
        )

        self.assertEqual(
            AccountIdentityLock.objects.get(pk=1).revision,
            original_revision
        )

    def test_lifecycle_action_visibility_matches_authorization(self):
        # Superuser administrators can manage another
        # account's lifecycle, but never their own.
        self.client.force_login(self.super_admin)

        response = self.client.get(self.detail_url())

        self.assertEqual(response.status_code, 200)

        self.assertContains(
            response,
            self.lifecycle_url(DEACTIVATE_ACCOUNT)
        )

        self.assertNotContains(
            response,
            self.lifecycle_url(REACTIVATE_ACCOUNT)
        )

        self.assertContains(
            response,
            "Deactivation required"
        )

        # Inactive accounts expose different actions.
        self.change_student_status(False)

        response = self.client.get(self.detail_url())

        self.assertContains(
            response,
            self.lifecycle_url(REACTIVATE_ACCOUNT)
        )

        self.assertContains(
            response,
            self.lifecycle_url(DELETE_ACCOUNT)
        )

        self.assertNotContains(
            response,
            self.lifecycle_url(DEACTIVATE_ACCOUNT)
        )

        # Ordinary administrators may manage activation
        # but may not permanently delete accounts.
        self.client.force_login(self.admin)

        response = self.client.get(self.detail_url())

        self.assertTrue(
            response.context["can_manage_account_status"]
        )

        self.assertFalse(
            response.context["can_delete_account"]
        )

        self.assertNotContains(
            response,
            self.lifecycle_url(DELETE_ACCOUNT)
        )

        # Self-management must remain unavailable.
        response = self.client.get(
            self.detail_url(self.admin)
        )

        self.assertFalse(
            response.context["can_manage_account_status"]
        )

        self.assertNotContains(
            response,
            'id="account-lifecycle-title"'
        )

    def test_lifecycle_endpoints_reject_unauthorized_requests(self):
        # Anonymous visitors must be redirected to login.
        url = self.lifecycle_url(DEACTIVATE_ACCOUNT)

        self.assertEqual(
            self.client.get(url).status_code,
            302
        )

        self.assertEqual(
            self.client.post(url, {}).status_code,
            302
        )

        scenarios = (
            (
                self.student,
                self.admin,
                DEACTIVATE_ACCOUNT
            ),
            (
                self.admin,
                self.super_admin,
                DEACTIVATE_ACCOUNT
            ),
            (
                self.admin,
                self.staff_account,
                DEACTIVATE_ACCOUNT
            ),
            (
                self.admin,
                self.student,
                DELETE_ACCOUNT
            ),
            (
                self.super_admin,
                self.super_admin,
                DEACTIVATE_ACCOUNT
            ),
            (
                self.super_admin,
                self.super_admin,
                DELETE_ACCOUNT
            ),
        )

        for actor, target, action in scenarios:

            with self.subTest(
                actor=actor.username,
                target=target.username,
                action=action
            ):

                self.client.force_login(actor)

                url = self.lifecycle_url(action, target)

                self.assertEqual(
                    self.client.get(url).status_code,
                    403
                )

                self.assertEqual(
                    self.client.post(
                        url,
                        {
                            "state_token": "invalid",
                            "confirm_change": "on",
                        }
                    ).status_code,
                    403
                )

                target.refresh_from_db()

                self.assertTrue(target.is_active)

    def test_lifecycle_endpoint_requires_valid_confirmation(self):
        # Missing or oversized tokens and absent
        # confirmation must prevent account changes.
        self.client.force_login(self.super_admin)

        token = self.get_endpoint_token(
            DEACTIVATE_ACCOUNT
        )

        scenarios = (
            (
                {"confirm_change": ""},
                "confirm_change"
            ),
            (
                {"state_token": ""},
                "state_token"
            ),
            (
                {"state_token": "x" * 1025},
                "state_token"
            ),
        )

        for overrides, error_field in scenarios:

            with self.subTest(field=error_field):

                response = self.client.post(
                    self.lifecycle_url(DEACTIVATE_ACCOUNT),
                    self.lifecycle_post_data(
                        token,
                        **overrides
                    )
                )

                self.assertEqual(response.status_code, 200)

                self.assertIn(
                    error_field,
                    response.context["form"].errors
                )

                self.student.refresh_from_db()

                self.assertTrue(self.student.is_active)

    def test_lifecycle_endpoint_deactivates_and_reactivates(self):
        # Verify the full administrative workflow and
        # preservation of independent account privileges.
        grant = self.assign_workspace_access()

        session_key = self.create_authenticated_session(
            self.student
        )

        original_password = self.student.password

        self.client.force_login(self.super_admin)

        token = self.get_endpoint_token(
            DEACTIVATE_ACCOUNT
        )

        response = self.client.post(
            self.lifecycle_url(DEACTIVATE_ACCOUNT),
            self.lifecycle_post_data(
                token,
                is_active="true",
                role="admin",
                is_staff="true",
                is_superuser="true"
            )
        )

        self.assertRedirects(
            response,
            self.detail_url(),
            fetch_redirect_response=False
        )

        self.student.refresh_from_db()
        self.student.profile.refresh_from_db()

        self.assertFalse(self.student.is_active)

        self.assertFalse(
            can_access_workspace(self.student)
        )

        self.assertFalse(
            ProjectAccess.objects.filter(
                pk=grant.pk
            ).exists()
        )

        self.assertFalse(
            Session.objects.filter(
                session_key=session_key
            ).exists()
        )

        self.assertEqual(
            self.student.profile.role,
            UserProfile.Role.REGULAR
        )

        self.assertFalse(self.student.is_staff)
        self.assertFalse(self.student.is_superuser)

        self.assertEqual(
            self.student.password,
            original_password
        )

        # Reactivation must use a fresh signed review.
        token = self.get_endpoint_token(
            REACTIVATE_ACCOUNT
        )

        response = self.client.post(
            self.lifecycle_url(REACTIVATE_ACCOUNT),
            self.lifecycle_post_data(token)
        )

        self.assertRedirects(
            response,
            self.detail_url(),
            fetch_redirect_response=False
        )

        self.student.refresh_from_db()

        self.assertTrue(self.student.is_active)

        self.assertFalse(
            can_access_workspace(self.student)
        )

        self.assertEqual(
            get_workspace_memberships(self.student),
            ()
        )

    def test_deletion_endpoint_requires_exact_username(self):
        # Only an exact username confirmation may
        # authorize permanent deletion.
        self.change_student_status(False)

        self.student.refresh_from_db()

        self.client.force_login(self.super_admin)

        token = self.get_endpoint_token(
            DELETE_ACCOUNT
        )

        account_id = self.student.pk

        invalid_usernames = (
            "",
            "incorrect_username",
            self.student.username.upper(),
            self.student.username + " ",
        )

        for username in invalid_usernames:

            with self.subTest(username=username):

                response = self.client.post(
                    self.lifecycle_url(DELETE_ACCOUNT),
                    self.lifecycle_post_data(
                        token,
                        confirmation_username=username
                    )
                )

                self.assertEqual(response.status_code, 200)

                self.assertIn(
                    "confirmation_username",
                    response.context["form"].errors
                )

                self.assertTrue(
                    get_user_model().objects.filter(
                        pk=account_id
                    ).exists()
                )

        # An eligible account with valid confirmation
        # may be permanently deleted.
        response = self.client.post(
            self.lifecycle_url(DELETE_ACCOUNT),
            self.lifecycle_post_data(token)
        )

        self.assertRedirects(
            response,
            reverse("user_management:user_list"),
            fetch_redirect_response=False
        )

        self.assertFalse(
            get_user_model().objects.filter(
                pk=account_id
            ).exists()
        )

    def test_deletion_endpoint_enforces_business_record_blockers(self):
        # Hiding a confirmation form is insufficient.
        # Direct POST requests must also be rejected.
        self.client.force_login(self.super_admin)

        url = self.lifecycle_url(DELETE_ACCOUNT)

        response = self.client.get(url)

        self.assertFalse(
            response.context["can_perform_operation"]
        )

        self.assertNotContains(
            response,
            'name="confirm_change"'
        )

        # Even a correctly signed confirmation cannot
        # authorize deletion of an active account.
        token = response.context["form"]["state_token"].value()

        response = self.client.post(
            url,
            self.lifecycle_post_data(token)
        )

        self.assertEqual(response.status_code, 200)

        self.student.refresh_from_db()

        self.assertTrue(self.student.is_active)

        # Deactivation alone is not sufficient when
        # protected historical records exist.
        self.change_student_status(False)

        self.student.refresh_from_db()

        order = Order.objects.create(
            user=self.student
        )

        response = self.client.get(url)

        self.assertFalse(
            response.context["can_perform_operation"]
        )

        self.assertContains(
            response,
            "historical orders"
        )

        token = response.context["form"]["state_token"].value()

        response = self.client.post(
            url,
            self.lifecycle_post_data(token)
        )

        self.assertEqual(response.status_code, 200)

        self.student.refresh_from_db()
        order.refresh_from_db()

        self.assertEqual(
            order.user_id,
            self.student.pk
        )

    def test_lifecycle_endpoint_rejects_stale_and_wrong_action_tokens(self):
        # Changes after confirmation must invalidate
        # the administrator's original review.
        self.client.force_login(self.super_admin)

        token = self.get_endpoint_token(
            DEACTIVATE_ACCOUNT
        )

        grant = self.assign_workspace_access()

        original_revision = (
            AccountIdentityLock.objects.get(pk=1).revision
        )

        url = self.lifecycle_url(DEACTIVATE_ACCOUNT)

        response = self.client.post(
            url,
            self.lifecycle_post_data(token)
        )

        self.assertRedirects(
            response,
            url,
            fetch_redirect_response=False
        )

        self.student.refresh_from_db()
        grant.refresh_from_db()

        self.assertTrue(self.student.is_active)

        self.assertEqual(
            AccountIdentityLock.objects.get(pk=1).revision,
            original_revision
        )

        # Reactivation confirmation must never
        # authorize permanent deletion.
        self.change_student_status(False)

        token = self.get_endpoint_token(
            REACTIVATE_ACCOUNT
        )

        url = self.lifecycle_url(DELETE_ACCOUNT)

        response = self.client.post(
            url,
            self.lifecycle_post_data(token)
        )

        self.assertRedirects(
            response,
            url,
            fetch_redirect_response=False
        )

        self.student.refresh_from_db()

        self.assertFalse(self.student.is_active)

        # Reject a manipulated signature as well.
        token = self.get_endpoint_token(
            DELETE_ACCOUNT
        )

        response = self.client.post(
            url,
            self.lifecycle_post_data(
                token + "invalid"
            )
        )

        self.assertRedirects(
            response,
            url,
            fetch_redirect_response=False
        )

        self.student.refresh_from_db()

    def test_lifecycle_endpoint_enforces_http_and_csrf_security(self):
        # Reject unsupported operations and accounts.
        self.client.force_login(self.super_admin)

        self.assertEqual(
            self.client.get(
                self.lifecycle_url("unsupported")
            ).status_code,
            404
        )

        missing_url = reverse(
            "user_management:user_lifecycle",
            kwargs={
                "pk": 999999,
                "action": DEACTIVATE_ACCOUNT,
            }
        )

        self.assertEqual(
            self.client.get(missing_url).status_code,
            404
        )

        url = self.lifecycle_url(DEACTIVATE_ACCOUNT)

        for method in ("PUT", "PATCH", "DELETE"):

            with self.subTest(method=method):

                response = self.client.generic(
                    method,
                    url
                )

                self.assertEqual(
                    response.status_code,
                    405
                )

        # A valid signed confirmation cannot replace
        # Django's mandatory CSRF protection.
        token = self.get_endpoint_token(
            DEACTIVATE_ACCOUNT
        )

        csrf_client = Client(
            enforce_csrf_checks=True
        )

        csrf_client.force_login(self.super_admin)

        response = csrf_client.post(
            url,
            self.lifecycle_post_data(token)
        )

        self.assertEqual(response.status_code, 403)

        self.student.refresh_from_db()

        self.assertTrue(self.student.is_active)

    def test_lifecycle_endpoint_handles_database_contention(self):
        # Temporary database contention must not
        # modify authorization or expose internal errors.
        grant = self.assign_workspace_access()

        self.client.force_login(self.super_admin)

        token = self.get_endpoint_token(
            DEACTIVATE_ACCOUNT
        )

        original_revision = (
            AccountIdentityLock.objects.get(pk=1).revision
        )

        url = self.lifecycle_url(DEACTIVATE_ACCOUNT)

        with patch(
            "core.account_identity."
            "AccountIdentityLock.objects.filter",
            side_effect=OperationalError(
                "database is locked"
            )
        ):

            response = self.client.post(
                url,
                self.lifecycle_post_data(token)
            )

        self.assertRedirects(
            response,
            url,
            fetch_redirect_response=False
        )

        self.student.refresh_from_db()
        grant.refresh_from_db()

        self.assertTrue(self.student.is_active)

        self.assertTrue(
            can_access_workspace(self.student)
        )

        self.assertEqual(
            AccountIdentityLock.objects.get(pk=1).revision,
            original_revision
        )