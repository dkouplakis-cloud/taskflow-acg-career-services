
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db.models.deletion import ProtectedError
from django.test import TestCase
from django.utils import timezone

from projects.models import Project, ProjectAccess
from tasks.models import Task


class ProjectOwnershipProtectionTests(TestCase):
    """
    Verify that deleting a user account cannot
    accidentally remove organizational projects
    or their associated records.
    """

    @classmethod
    def setUpTestData(cls):
        User = get_user_model()

        # Create an isolated project owner.
        cls.owner = User.objects.create_user(
            username="ownership_test_owner",
            email="ownership.owner@example.com"
        )

        # Create a separate account with project access.
        cls.collaborator = User.objects.create_user(
            username="ownership_test_collaborator",
            email="ownership.collaborator@example.com"
        )

        # Create an organizational project.
        cls.project = Project.objects.create(
            owner=cls.owner,
            name="Protected Ownership Test Project"
        )

        # Associate a task with the protected project.
        cls.task = Task.objects.create(
            project=cls.project,
            name="Protected Test Task",
            due_date=(
                timezone.localdate()
                + timedelta(days=7)
            )
        )

        # Establish an explicit project access grant.
        cls.grant = ProjectAccess.objects.create(
            project=cls.project,
            user=cls.collaborator,
            access_level=ProjectAccess.AccessLevel.VIEWER
        )

    def assert_business_records_preserved(self):
        """Verify that all associated records remain intact."""

        User = get_user_model()

        self.assertTrue(
            User.objects.filter(
                pk=self.owner.pk
            ).exists()
        )

        self.project.refresh_from_db()
        self.task.refresh_from_db()
        self.grant.refresh_from_db()

        self.assertEqual(
            self.project.owner_id,
            self.owner.pk
        )

        self.assertEqual(
            self.task.project_id,
            self.project.pk
        )

        self.assertEqual(
            self.grant.project_id,
            self.project.pk
        )

        self.assertEqual(
            self.grant.user_id,
            self.collaborator.pk
        )

    def test_project_owner_deletion_is_protected(self):
        # Direct account deletion must be rejected
        # without removing associated business records.
        with self.assertRaises(ProtectedError):
            self.owner.delete()

        self.assert_business_records_preserved()

    def test_bulk_owner_deletion_is_protected(self):
        # QuerySet deletion must enforce the same
        # ownership protection as instance deletion.
        User = get_user_model()

        with self.assertRaises(ProtectedError):
            User.objects.filter(
                pk=self.owner.pk
            ).delete()

        self.assert_business_records_preserved()

    def test_non_owner_deletion_preserves_project(self):
        # Removing a non-owner account may remove
        # its access grants but not the project itself.
        collaborator_id = self.collaborator.pk
        grant_id = self.grant.pk

        self.collaborator.delete()

        User = get_user_model()

        self.assertFalse(
            User.objects.filter(
                pk=collaborator_id
            ).exists()
        )

        self.assertFalse(
            ProjectAccess.objects.filter(
                pk=grant_id
            ).exists()
        )

        self.project.refresh_from_db()
        self.task.refresh_from_db()

        self.assertEqual(
            self.project.owner_id,
            self.owner.pk
        )

        self.assertEqual(
            self.task.project_id,
            self.project.pk
        )

    def test_former_owner_can_be_deleted_after_transfer(self):
        # Once project ownership is explicitly resolved,
        # the previous owner can be removed safely.
        former_owner_id = self.owner.pk

        self.project.owner = self.collaborator

        self.project.save(
            update_fields=["owner"]
        )

        self.owner.delete()

        User = get_user_model()

        self.assertFalse(
            User.objects.filter(
                pk=former_owner_id
            ).exists()
        )

        self.project.refresh_from_db()
        self.task.refresh_from_db()
        self.grant.refresh_from_db()

        self.assertEqual(
            self.project.owner_id,
            self.collaborator.pk
        )

        self.assertEqual(
            self.task.project_id,
            self.project.pk
        )

        self.assertEqual(
            self.grant.project_id,
            self.project.pk
        )