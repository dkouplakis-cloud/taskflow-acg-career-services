
"""
Regression tests for project team consistency,
task assignment validation and atomic persistence.
"""

from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from contextlib import contextmanager
from core.account_identity import AccountIdentityBusyError
from core.models import TeamMember, UserProfile
from tasks.forms import TaskForm
from tasks.models import Task
from django.db.models import F
from .forms import ProjectForm
from .models import Project


class AssignmentIntegrityTests(TestCase):
    """Protect project participants and their task assignments."""

    @classmethod
    def setUpTestData(cls):
        """Create isolated workspace fixtures."""

        User = get_user_model()

        cls.staff = User.objects.create_user(
            username="assignment_integrity_staff",
            email="assignment.integrity@example.com",
        )

        cls.staff.profile.role = UserProfile.Role.POWER
        cls.staff.profile.save(update_fields=["role"])

        group, _ = Group.objects.get_or_create(
            name="Career Services Staff"
        )

        cls.staff.groups.add(group)

        # Reuse the Career Services roster populated
        # by the existing database seed migration.
        members = list(
            TeamMember.objects.filter(
                is_active=True
            ).order_by("pk")[:3]
        )

        if len(members) < 3:
            raise RuntimeError(
                "Assignment tests require at least "
                "three active Career Services members."
            )

        cls.manager = members[0]
        cls.collaborator = members[1]
        cls.other_member = members[2]

        cls.project = Project.objects.create(
            owner=cls.staff,
            name="Assignment Integrity Project",
            description="Project validation fixture.",
            status=Project.Status.ACTIVE,
            project_manager=cls.manager,
            deadline=timezone.localdate() + timedelta(days=14),
        )

        cls.project.collaborators.add(
            cls.collaborator
        )

        cls.task = Task.objects.create(
            project=cls.project,
            name="Prepare workshop materials",
            description="Task assignment fixture.",
            assignee=cls.collaborator,
            status=Task.Status.PENDING,
            priority=Task.Priority.MEDIUM,
            due_date=timezone.localdate() + timedelta(days=7),
        )

    def setUp(self):
        """Authenticate an authorized Career Services account."""

        self.client.force_login(self.staff)

        self.today = timezone.localdate()

        self.create_url = reverse(
            "projects:project_create"
        )

        self.update_url = reverse(
            "projects:project_update",
            args=[self.project.pk],
        )

    def project_data(self, **overrides):
        """Return valid project form data with optional overrides."""

        data = {
            "name": self.project.name,
            "description": self.project.description,
            "status": Project.Status.ACTIVE,
            "deadline": self.project.deadline.isoformat(),
            "project_manager": self.manager.pk,
            "collaborators": [self.collaborator.pk],
        }

        data.update(overrides)

        return data

    def task_data(self, **overrides):
        """Return valid task form data with optional overrides."""

        data = {
            "name": self.task.name,
            "description": self.task.description,
            "status": Task.Status.PENDING,
            "priority": Task.Priority.MEDIUM,
            "due_date": self.task.due_date.isoformat(),
            "assignee": self.collaborator.pk,
        }

        data.update(overrides)

        return data

    def test_project_manager_is_required(self):
        """Projects cannot be created without a manager."""

        form = ProjectForm(
            data=self.project_data(
                project_manager=""
            )
        )

        self.assertFalse(form.is_valid())

        self.assertIn(
            "project_manager",
            form.errors,
        )

    def test_manager_cannot_also_be_collaborator(self):
        """The manager and collaborator roles must not overlap."""

        form = ProjectForm(
            data=self.project_data(
                collaborators=[
                    self.manager.pk,
                    self.collaborator.pk,
                ]
            )
        )

        self.assertFalse(form.is_valid())

        self.assertIn(
            "collaborators",
            form.errors,
        )

    def test_inactive_members_cannot_receive_project_roles(self):
        """Inactive staff cannot be selected for new assignments."""

        TeamMember.objects.filter(
            pk=self.other_member.pk
        ).update(
            is_active=False
        )

        cases = [
            (
                "project_manager",
                self.other_member.pk,
            ),
            (
                "collaborators",
                [self.other_member.pk],
            ),
        ]

        for field, value in cases:

            with self.subTest(field=field):

                form = ProjectForm(
                    data=self.project_data(
                        **{field: value}
                    )
                )

                self.assertFalse(form.is_valid())

                self.assertIn(
                    field,
                    form.errors,
                )

    def test_collaborator_with_tasks_cannot_be_removed(self):
        """Participants with assigned tasks must remain on the team."""

        form = ProjectForm(
            data=self.project_data(
                collaborators=[]
            ),
            instance=self.project,
        )

        self.assertFalse(form.is_valid())

        self.assertIn(
            "Reassign those tasks",
            " ".join(form.non_field_errors()),
        )

    def test_manager_with_tasks_cannot_be_removed(self):
        """Replacing a manager must preserve valid task assignments."""

        Task.objects.filter(
            pk=self.task.pk
        ).update(
            assignee=self.manager
        )

        form = ProjectForm(
            data=self.project_data(
                project_manager=self.other_member.pk
            ),
            instance=self.project,
        )

        self.assertFalse(form.is_valid())

        self.assertTrue(
            form.non_field_errors()
        )

    def test_manager_and_collaborator_can_exchange_roles(self):
        """Role changes are valid when both participants remain."""

        form = ProjectForm(
            data=self.project_data(
                project_manager=self.collaborator.pk,
                collaborators=[self.manager.pk],
            ),
            instance=self.project,
        )

        self.assertTrue(
            form.is_valid(),
            form.errors.as_text(),
        )

        form.save()

        self.project.refresh_from_db()
        self.task.refresh_from_db()

        self.assertEqual(
            self.project.project_manager_id,
            self.collaborator.pk,
        )

        self.assertEqual(
            set(
                self.project.collaborators.values_list(
                    "pk",
                    flat=True,
                )
            ),
            {self.manager.pk},
        )

        self.assertEqual(
            self.task.assignee_id,
            self.collaborator.pk,
        )

    def test_completed_tasks_also_protect_participants(self):
        """Completed task assignments must not become inconsistent."""

        Task.objects.filter(
            pk=self.task.pk
        ).update(
            status=Task.Status.COMPLETED
        )

        form = ProjectForm(
            data=self.project_data(
                collaborators=[]
            ),
            instance=self.project,
        )

        self.assertFalse(form.is_valid())

        self.assertTrue(
            form.non_field_errors()
        )

    def test_participant_can_be_removed_after_task_reassignment(self):
        """Removal is allowed after responsibilities are reassigned."""

        Task.objects.filter(
            pk=self.task.pk
        ).update(
            assignee=self.manager
        )

        form = ProjectForm(
            data=self.project_data(
                collaborators=[]
            ),
            instance=self.project,
        )

        self.assertTrue(
            form.is_valid(),
            form.errors.as_text(),
        )

        form.save()

        self.assertFalse(
            self.project.collaborators.exists()
        )

        self.task.refresh_from_db()

        self.assertEqual(
            self.task.assignee_id,
            self.manager.pk,
        )

    def test_new_past_project_deadline_is_rejected(self):
        """New projects cannot receive deadlines in the past."""

        form = ProjectForm(
            data=self.project_data(
                deadline=(
                    self.today - timedelta(days=1)
                ).isoformat()
            )
        )

        self.assertFalse(form.is_valid())
        self.assertIn("deadline", form.errors)

    def test_unchanged_overdue_project_deadline_is_allowed(self):
        """Editing an overdue project must remain possible."""

        overdue_date = (
            self.today - timedelta(days=5)
        )

        Project.objects.filter(
            pk=self.project.pk
        ).update(
            deadline=overdue_date
        )

        self.project.refresh_from_db()

        form = ProjectForm(
            data=self.project_data(),
            instance=self.project,
        )

        self.assertTrue(
            form.is_valid(),
            form.errors.as_text(),
        )

        # A newly selected past date must still be rejected.
        changed_form = ProjectForm(
            data=self.project_data(
                deadline=(
                    overdue_date - timedelta(days=1)
                ).isoformat()
            ),
            instance=self.project,
        )

        self.assertFalse(
            changed_form.is_valid()
        )

        self.assertIn(
            "deadline",
            changed_form.errors,
        )

    def test_task_requires_active_project_participant(self):
        """Task assignees must be active members of the project."""

        for assignee in ("", self.other_member.pk):

            with self.subTest(assignee=assignee):

                form = TaskForm(
                    data=self.task_data(
                        assignee=assignee
                    ),
                    project=self.project,
                )

                self.assertFalse(form.is_valid())

                self.assertIn(
                    "assignee",
                    form.errors,
                )

        TeamMember.objects.filter(
            pk=self.collaborator.pk
        ).update(
            is_active=False
        )

        inactive_form = TaskForm(
            data=self.task_data(),
            project=self.project,
        )

        self.assertFalse(
            inactive_form.is_valid()
        )

        self.assertIn(
            "assignee",
            inactive_form.errors,
        )

    def test_task_due_date_validation_preserves_overdue_tasks(self):
        """Reject new past dates but retain unchanged overdue dates."""

        overdue_date = (
            self.today - timedelta(days=5)
        )

        new_form = TaskForm(
            data=self.task_data(
                due_date=overdue_date.isoformat()
            ),
            project=self.project,
        )

        self.assertFalse(new_form.is_valid())
        self.assertIn("due_date", new_form.errors)

        Task.objects.filter(
            pk=self.task.pk
        ).update(
            due_date=overdue_date
        )

        self.task.refresh_from_db()

        existing_form = TaskForm(
            data=self.task_data(),
            instance=self.task,
            project=self.project,
        )

        self.assertTrue(
            existing_form.is_valid(),
            existing_form.errors.as_text(),
        )

        changed_form = TaskForm(
            data=self.task_data(
                due_date=(
                    overdue_date - timedelta(days=1)
                ).isoformat()
            ),
            instance=self.task,
            project=self.project,
        )

        self.assertFalse(
            changed_form.is_valid()
        )

        self.assertIn(
            "due_date",
            changed_form.errors,
        )

    def test_invalid_project_update_preserves_database(self):
        """Rejected team changes must not modify existing records."""

        original_name = self.project.name

        response = self.client.post(
            self.update_url,
            self.project_data(
                name="Invalid updated project name",
                collaborators=[],
            ),
        )

        self.assertEqual(
            response.status_code,
            200,
        )

        self.assertTrue(
            response.context["form"].non_field_errors()
        )

        self.assertContains(
            response,
            "Reassign those tasks",
        )

        self.project.refresh_from_db()
        self.task.refresh_from_db()

        self.assertEqual(
            self.project.name,
            original_name,
        )

        self.assertEqual(
            self.project.project_manager_id,
            self.manager.pk,
        )

        self.assertEqual(
            set(
                self.project.collaborators.values_list(
                    "pk",
                    flat=True,
                )
            ),
            {self.collaborator.pk},
        )

        self.assertEqual(
            self.task.assignee_id,
            self.collaborator.pk,
        )

    def test_project_creation_assigns_owner_on_server(self):
        """Successful creation must persist the owner and team."""

        response = self.client.post(
            self.create_url,
            self.project_data(
                name="New Integrity Project"
            ),
        )

        self.assertRedirects(
            response,
            reverse("projects:project_list"),
        )

        project = Project.objects.get(
            name="New Integrity Project"
        )

        self.assertEqual(
            project.owner_id,
            self.staff.pk,
        )

        self.assertEqual(
            project.project_manager_id,
            self.manager.pk,
        )

        self.assertEqual(
            set(
                project.collaborators.values_list(
                    "pk",
                    flat=True,
                )
            ),
            {self.collaborator.pk},
        )

    def test_project_creation_rolls_back_on_relationship_failure(self):
        """A failed collaborator save must roll back project creation."""

        original_count = Project.objects.count()

        original_save_m2m = ProjectForm._save_m2m

        def failing_save_m2m(form):
            # Persist the relationships first, then simulate
            # a failure before the transaction completes.
            original_save_m2m(form)

            raise RuntimeError(
                "Simulated collaborator persistence failure."
            )

        with patch.object(
            ProjectForm,
            "_save_m2m",
            autospec=True,
            side_effect=failing_save_m2m,
        ):

            with self.assertRaises(RuntimeError):

                self.client.post(
                    self.create_url,
                    self.project_data(
                        name="Rollback Creation Project"
                    ),
                )

        self.assertEqual(
            Project.objects.count(),
            original_count,
        )

        self.assertFalse(
            Project.objects.filter(
                name="Rollback Creation Project"
            ).exists()
        )

    def test_project_update_rolls_back_on_relationship_failure(self):
        """A failed team update must restore project fields and roles."""

        original_name = self.project.name

        original_save_m2m = ProjectForm._save_m2m

        def failing_save_m2m(form):
            # Simulate failure after writing the new team.
            original_save_m2m(form)

            raise RuntimeError(
                "Simulated project update failure."
            )

        with patch.object(
            ProjectForm,
            "_save_m2m",
            autospec=True,
            side_effect=failing_save_m2m,
        ):

            with self.assertRaises(RuntimeError):

                self.client.post(
                    self.update_url,
                    self.project_data(
                        name="Rollback Updated Project",
                        project_manager=self.collaborator.pk,
                        collaborators=[
                            self.manager.pk,
                            self.other_member.pk,
                        ],
                    ),
                )

        self.project.refresh_from_db()
        self.task.refresh_from_db()

        self.assertEqual(
            self.project.name,
            original_name,
        )

        self.assertEqual(
            self.project.project_manager_id,
            self.manager.pk,
        )

        self.assertEqual(
            set(
                self.project.collaborators.values_list(
                    "pk",
                    flat=True,
                )
            ),
            {self.collaborator.pk},
        )

        self.assertEqual(
            self.task.assignee_id,
            self.collaborator.pk,
        )

    def test_workspace_mutations_handle_database_contention(self):
        """Temporary database contention must fail without data loss."""

        operations = [
            (
                self.create_url,
                self.project_data(name="Busy Project"),
            ),
            (
                self.update_url,
                self.project_data(name="Busy Update"),
            ),
            (
                reverse(
                    "projects:task_create",
                    args=[self.project.pk],
                ),
                self.task_data(name="Busy Task"),
            ),
            (
                reverse(
                    "projects:task_update",
                    args=[self.project.pk, self.task.pk],
                ),
                self.task_data(name="Busy Task Update"),
            ),
            (
                reverse(
                    "projects:task_complete",
                    args=[self.project.pk, self.task.pk],
                ),
                {},
            ),
            (
                reverse(
                    "projects:task_delete",
                    args=[self.project.pk, self.task.pk],
                ),
                {},
            ),
        ]

        original_project_count = Project.objects.count()
        original_task_count = Task.objects.count()
        original_project_name = self.project.name
        original_task_name = self.task.name
        original_task_status = self.task.status

        for url, data in operations:

            with self.subTest(url=url):

                with patch(
                    "projects.transactions.account_identity_transaction",
                    side_effect=AccountIdentityBusyError(
                        "PRIVATE_DATABASE_LOCK_DETAILS"
                    ),
                ) as lock:

                    response = self.client.post(url, data)

                lock.assert_called_once()

                self.assertEqual(
                    response.status_code,
                    503,
                )

                self.assertEqual(
                    response.headers["Retry-After"],
                    "1",
                )

                self.assertIn(
                    "no-store",
                    response.headers["Cache-Control"],
                )

                self.assertContains(
                    response,
                    "The workspace is temporarily busy.",
                    status_code=503,
                )

                self.assertNotContains(
                    response,
                    "PRIVATE_DATABASE_LOCK_DETAILS",
                    status_code=503,
                )

        self.project.refresh_from_db()
        self.task.refresh_from_db()

        self.assertEqual(
            Project.objects.count(),
            original_project_count,
        )

        self.assertEqual(
            Task.objects.count(),
            original_task_count,
        )

        self.assertEqual(
            self.project.name,
            original_project_name,
        )

        self.assertEqual(
            self.task.name,
            original_task_name,
        )

        self.assertEqual(
            self.task.status,
            original_task_status,
        )

        self.assertEqual(
            self.task.assignee_id,
            self.collaborator.pk,
        )

    def test_read_only_requests_do_not_acquire_write_lock(self):
        """Safe requests must not unnecessarily serialize writes."""

        urls = [
            self.create_url,
            self.update_url,
            reverse(
                "projects:task_create",
                args=[self.project.pk],
            ),
            reverse(
                "projects:task_update",
                args=[self.project.pk, self.task.pk],
            ),
        ]

        with patch(
            "projects.transactions.account_identity_transaction"
        ) as lock:

            for url in urls:

                with self.subTest(url=url):

                    response = self.client.get(url)

                    self.assertEqual(
                        response.status_code,
                        200,
                    )

            for route_name in (
                "projects:task_complete",
                "projects:task_delete",
            ):

                url = reverse(
                    route_name,
                    args=[self.project.pk, self.task.pk],
                )

                response = self.client.get(url)

                self.assertEqual(
                    response.status_code,
                    405,
                )

        lock.assert_not_called()

    def test_workspace_authorization_is_rechecked_after_lock(self):
        """Reject a mutation when workspace authorization is revoked."""

        original_name = self.project.name

        @contextmanager
        def simulated_lock():
            # Simulate permission revocation between the
            # initial authorization check and lock acquisition.
            self.staff.groups.clear()
            yield

        with patch(
            "projects.transactions.account_identity_transaction",
            side_effect=simulated_lock,
        ) as lock:

            response = self.client.post(
                self.update_url,
                self.project_data(
                    name="Unauthorized Project Update"
                ),
            )

        lock.assert_called_once()

        self.assertEqual(
            response.status_code,
            403,
        )

        self.project.refresh_from_db()

        self.assertEqual(
            self.project.name,
            original_name,
        )

    def test_workspace_session_is_revalidated_after_lock(self):
        """A revoked session must not persist workspace changes."""

        original_name = self.project.name

        @contextmanager
        def simulated_lock():

            # Simulate session revocation after middleware
            # authentication but before the protected write.
            UserProfile.objects.filter(
                user=self.staff
            ).update(
                session_generation=F(
                    "session_generation"
                ) + 1
            )

            yield

        with patch(
            "projects.transactions.account_identity_transaction",
            side_effect=simulated_lock,
        ) as lock:

            response = self.client.post(
                self.update_url,
                self.project_data(
                    name="Revoked Session Update"
                ),
            )

        lock.assert_called_once()

        self.assertEqual(
            response.status_code,
            403,
        )

        self.project.refresh_from_db()

        self.assertEqual(
            self.project.name,
            original_name,
        )