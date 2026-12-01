
"""
Regression tests for project team consistency,
task assignment validation and atomic persistence.
"""

from datetime import timedelta
from unittest.mock import patch
from html.parser import HTMLParser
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
from django.test import Client
from .models import ProjectAccess
from urllib.parse import urlencode
from datetime import date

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
                    "projects:task_change_status",
                    args=[self.project.pk, self.task.pk],
                ),
                {
                    "status": Task.Status.IN_PROGRESS,
                },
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

    def test_workspace_filter_form_preserves_selected_view(self):
        """Both workspace views require a valid task filter form."""

        class FilterFormParser(HTMLParser):

            def __init__(self):
                super().__init__()
                self.inside_filter = False
                self.forms = []
                self.controls = {}

            def handle_starttag(self, tag, attrs):
                attributes = dict(attrs)

                if tag == "form":
                    self.inside_filter = (
                        "tf-taskfilter" in
                        attributes.get("class", "").split()
                    )

                    if self.inside_filter:
                        self.forms.append(attributes)

                elif self.inside_filter:
                    if tag in ("input", "select"):
                        name = attributes.get("name")

                        if name:
                            self.controls[name] = attributes

            def handle_endtag(self, tag):
                if tag == "form":
                    self.inside_filter = False

        url = reverse(
            "projects:project_detail",
            args=[self.project.pk],
        )

        for workspace_view in ("list", "board", "calendar"):

            with self.subTest(view=workspace_view):

                response = self.client.get(
                    url,
                    {"view": workspace_view},
                )

                self.assertEqual(response.status_code, 200)

                parser = FilterFormParser()
                parser.feed(response.content.decode("utf-8"))

                self.assertEqual(len(parser.forms), 1)
                self.assertEqual(parser.forms[0]["method"], "get")
                self.assertEqual(parser.forms[0]["action"], url)

                for field in ("view", "q", "status", "priority", "sort"):
                    self.assertIn(field, parser.controls)

                self.assertEqual(
                    parser.controls["view"]["type"],
                    "hidden",
                )

                self.assertEqual(
                    parser.controls["view"]["value"],
                    workspace_view,
                )

                if workspace_view == "calendar":

                    self.assertIn(
                        "month",
                        parser.controls,
                    )

                    self.assertEqual(
                        parser.controls["month"]["type"],
                        "hidden",
                    )

                    self.assertEqual(
                        parser.controls["month"]["value"],
                        response.context[
                            "displayed_month"
                        ].strftime("%Y-%m"),
                    )

    def test_task_status_supports_all_transitions(self):
        """Every valid status transition must persist."""

        url = reverse(
            "projects:task_change_status",
            args=[self.project.pk, self.task.pk],
        )

        board_url = (
            reverse(
                "projects:project_detail",
                args=[self.project.pk],
            )
            + "?view=board"
        )

        original_assignee = self.task.assignee_id
        original_priority = self.task.priority
        original_due_date = self.task.due_date
        original_name = self.task.name
        original_description = self.task.description

        # Exercise all six transitions between
        # different task statuses.
        transitions = (
            Task.Status.IN_PROGRESS,
            Task.Status.COMPLETED,
            Task.Status.PENDING,
            Task.Status.COMPLETED,
            Task.Status.IN_PROGRESS,
            Task.Status.PENDING,
        )

        for status in transitions:

            with self.subTest(status=status):

                response = self.client.post(
                    url,
                    {"status": status},
                )

                self.assertRedirects(
                    response,
                    board_url,
                    fetch_redirect_response=False,
                )

                self.task.refresh_from_db()

                self.assertEqual(
                    self.task.status,
                    status,
                )

                self.assertEqual(
                    self.task.assignee_id,
                    original_assignee,
                )

                self.assertEqual(
                    self.task.priority,
                    original_priority,
                )

                self.assertEqual(
                    self.task.due_date,
                    original_due_date,
                )

                self.assertEqual(
                    self.task.name,
                    original_name,
                )

                self.assertEqual(
                    self.task.description,
                    original_description,
                )

    def test_task_status_repeated_value_is_safe(self):
        """Submitting the existing status must not rewrite the task."""

        url = reverse(
            "projects:task_change_status",
            args=[self.project.pk, self.task.pk],
        )

        original_status = self.task.status
        original_updated_at = self.task.updated_at

        response = self.client.post(
            url,
            {"status": original_status},
        )

        self.assertEqual(response.status_code, 302)

        self.task.refresh_from_db()

        self.assertEqual(
            self.task.status,
            original_status,
        )

        self.assertEqual(
            self.task.updated_at,
            original_updated_at,
        )

    def test_task_status_rejects_invalid_submissions(self):
        """Reject missing, invalid and ambiguous status values."""

        url = reverse(
            "projects:task_change_status",
            args=[self.project.pk, self.task.pk],
        )

        original_status = self.task.status
        original_updated_at = self.task.updated_at

        cases = (
            {},
            {"status": ""},
            {"status": "invalid"},
            {"status": "COMPLETED"},
            {"status": "x" * 10000},
            {"status": ["pending", "completed"]},
            {"status": ["completed", "completed"]},
        )

        for data in cases:

            with self.subTest(data=data):

                response = self.client.post(
                    url,
                    data,
                )

                self.assertEqual(
                    response.status_code,
                    400,
                )

                self.task.refresh_from_db()

                self.assertEqual(
                    self.task.status,
                    original_status,
                )

                self.assertEqual(
                    self.task.updated_at,
                    original_updated_at,
                )

    def test_task_status_requires_post(self):
        """Read-only requests must not change task status."""

        url = reverse(
            "projects:task_change_status",
            args=[self.project.pk, self.task.pk],
        )

        original_status = self.task.status

        for method in ("get", "head"):

            with self.subTest(method=method):

                response = getattr(
                    self.client,
                    method,
                )(url)

                self.assertEqual(
                    response.status_code,
                    405,
                )

        self.task.refresh_from_db()

        self.assertEqual(
            self.task.status,
            original_status,
        )

    def test_task_status_requires_csrf_token(self):
        """Authenticated requests still require CSRF protection."""

        client = Client(
            enforce_csrf_checks=True
        )

        client.force_login(self.staff)

        url = reverse(
            "projects:task_change_status",
            args=[self.project.pk, self.task.pk],
        )

        original_status = self.task.status

        response = client.post(
            url,
            {"status": Task.Status.COMPLETED},
        )

        self.assertEqual(
            response.status_code,
            403,
        )

        self.task.refresh_from_db()

        self.assertEqual(
            self.task.status,
            original_status,
        )

    def test_task_status_respects_project_grants(self):
        """Only explicitly authorized Contributors may modify tasks."""

        User = get_user_model()

        scoped_user = User.objects.create_user(
            username="status_transition_contributor",
        )

        group, _ = Group.objects.get_or_create(
            name="Career Services Student Assistants",
        )

        scoped_user.groups.add(group)

        grant = ProjectAccess.objects.create(
            project=self.project,
            user=scoped_user,
            access_level=ProjectAccess.AccessLevel.VIEWER,
        )

        self.client.force_login(scoped_user)

        url = reverse(
            "projects:task_change_status",
            args=[self.project.pk, self.task.pk],
        )

        # Viewer access must remain read-only.
        response = self.client.post(
            url,
            {"status": Task.Status.COMPLETED},
        )

        self.assertEqual(
            response.status_code,
            403,
        )

        self.task.refresh_from_db()

        self.assertEqual(
            self.task.status,
            Task.Status.PENDING,
        )

        # Contributor access permits status changes.
        grant.access_level = (
            ProjectAccess.AccessLevel.CONTRIBUTOR
        )

        grant.save(update_fields=["access_level"])

        response = self.client.post(
            url,
            {"status": Task.Status.IN_PROGRESS},
        )

        self.assertEqual(
            response.status_code,
            302,
        )

        self.task.refresh_from_db()

        self.assertEqual(
            self.task.status,
            Task.Status.IN_PROGRESS,
        )

        # Removing the grant must revoke project access.
        grant.delete()

        response = self.client.post(
            url,
            {"status": Task.Status.COMPLETED},
        )

        self.assertEqual(
            response.status_code,
            404,
        )

        self.task.refresh_from_db()

        self.assertEqual(
            self.task.status,
            Task.Status.IN_PROGRESS,
        )

    def test_task_status_rejects_cross_project_identifier(self):
        """A valid task ID must belong to the requested project."""

        other_project = Project.objects.create(
            owner=self.staff,
            name="Other Status Project",
            project_manager=self.manager,
            status=Project.Status.ACTIVE,
        )

        url = reverse(
            "projects:task_change_status",
            args=[other_project.pk, self.task.pk],
        )

        original_status = self.task.status

        response = self.client.post(
            url,
            {"status": Task.Status.COMPLETED},
        )

        self.assertEqual(
            response.status_code,
            404,
        )

        self.task.refresh_from_db()

        self.assertEqual(
            self.task.status,
            original_status,
        )

    def test_task_status_preserves_workspace_filters(self):
        """Status changes must preserve applied Board filters."""

        url = reverse(
            "projects:task_change_status",
            args=[self.project.pk, self.task.pk],
        )

        response = self.client.post(
            url,
            {
                "status": Task.Status.IN_PROGRESS,
                "return_q": self.task.name,
                "return_status": Task.Status.PENDING,
                "return_priority": Task.Priority.MEDIUM,
                "return_sort": "name_az",
            },
        )

        expected_parameters = {
            "view": "board",
            "q": self.task.name,
            "status": Task.Status.PENDING,
            "priority": Task.Priority.MEDIUM,
            "sort": "name_az",
        }

        board_url = reverse(
            "projects:project_detail",
            args=[self.project.pk],
        )

        self.assertRedirects(
            response,
            f"{board_url}?{urlencode(expected_parameters)}",
            fetch_redirect_response=False,
        )

        self.task.refresh_from_db()

        self.assertEqual(
            self.task.status,
            Task.Status.IN_PROGRESS,
        )

        # The task no longer matches the Pending filter.
        filtered_response = self.client.get(
            board_url,
            expected_parameters,
        )

        self.assertEqual(
            filtered_response.status_code,
            200,
        )

        self.assertEqual(
            filtered_response.context["visible_task_count"],
            0,
        )

    def test_task_status_rejects_unsafe_return_parameters(self):
        """Manipulated filters cannot control the redirect target."""

        url = reverse(
            "projects:task_change_status",
            args=[self.project.pk, self.task.pk],
        )

        response = self.client.post(
            url,
            {
                "status": Task.Status.COMPLETED,
                "return_q": "x" * 1000,
                "return_status": "invalid",
                "return_priority": "invalid",
                "return_sort": "invalid",
                "next": "https://example.com/",
            },
        )

        board_url = reverse(
            "projects:project_detail",
            args=[self.project.pk],
        )

        expected_parameters = {
            "view": "board",
            "q": "x" * 200,
        }

        self.assertRedirects(
            response,
            f"{board_url}?{urlencode(expected_parameters)}",
            fetch_redirect_response=False,
        )

        self.task.refresh_from_db()

        self.assertEqual(
            self.task.status,
            Task.Status.COMPLETED,
        )

    def test_task_status_rechecks_session_after_lock(self):
        """
        A revoked authenticated session must not
        persist a task status change.
        """

        url = reverse(
            "projects:task_change_status",
            args=[self.project.pk, self.task.pk],
        )

        original_status = self.task.status
        original_updated_at = self.task.updated_at

        @contextmanager
        def simulated_lock():

            # Simulate session revocation after the
            # initial authentication checks.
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
                url,
                {
                    "status": Task.Status.COMPLETED,
                },
            )

        lock.assert_called_once()

        self.assertEqual(
            response.status_code,
            403,
        )

        self.task.refresh_from_db()

        self.assertEqual(
            self.task.status,
            original_status,
        )

        self.assertEqual(
            self.task.updated_at,
            original_updated_at,
        )

    def test_project_calendar_places_task_on_due_date(self):
        """Project tasks must appear on their persistent due dates."""

        url = reverse(
            "projects:project_detail",
            args=[self.project.pk],
        )

        response = self.client.get(
            url,
            {
                "view": "calendar",
                "month": self.task.due_date.strftime("%Y-%m"),
            },
        )

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            response.context["workspace_view"],
            "calendar",
        )

        matching_cells = [
            cell
            for week in response.context["calendar_task_weeks"]
            for cell in week
            if cell["date"] == self.task.due_date
        ]

        self.assertEqual(len(matching_cells), 1)

        self.assertEqual(
            [task.pk for task in matching_cells[0]["tasks"]],
            [self.task.pk],
        )

    def test_project_calendar_respects_task_filters(self):
        """Calendar must use the same filtered dataset as List."""

        url = reverse(
            "projects:project_detail",
            args=[self.project.pk],
        )

        response = self.client.get(
            url,
            {
                "view": "calendar",
                "month": self.task.due_date.strftime("%Y-%m"),
                "status": Task.Status.COMPLETED,
            },
        )

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            response.context["visible_task_count"],
            0,
        )

        calendar_tasks = [
            task
            for week in response.context["calendar_task_weeks"]
            for cell in week
            for task in cell["tasks"]
        ]

        self.assertEqual(calendar_tasks, [])

    def test_project_calendar_excludes_other_project_tasks(self):
        """A project calendar must never include unrelated tasks."""

        other_project = Project.objects.create(
            owner=self.staff,
            name="Other Calendar Project",
            project_manager=self.manager,
            status=Project.Status.ACTIVE,
        )

        other_task = Task.objects.create(
            project=other_project,
            name="Unrelated Calendar Task",
            assignee=self.manager,
            status=Task.Status.PENDING,
            priority=Task.Priority.MEDIUM,
            due_date=self.task.due_date,
        )

        url = reverse(
            "projects:project_detail",
            args=[self.project.pk],
        )

        response = self.client.get(
            url,
            {
                "view": "calendar",
                "month": self.task.due_date.strftime("%Y-%m"),
            },
        )

        self.assertEqual(response.status_code, 200)

        calendar_task_ids = [
            task.pk
            for week in response.context["calendar_task_weeks"]
            for cell in week
            for task in cell["tasks"]
        ]

        self.assertIn(
            self.task.pk,
            calendar_task_ids,
        )

        self.assertNotIn(
            other_task.pk,
            calendar_task_ids,
        )

    def test_project_calendar_supports_empty_projects(self):
        """Projects without tasks must retain a usable calendar."""

        empty_project = Project.objects.create(
            owner=self.staff,
            name="Empty Calendar Project",
            project_manager=self.manager,
            status=Project.Status.PLANNED,
        )

        url = reverse(
            "projects:project_detail",
            args=[empty_project.pk],
        )

        response = self.client.get(
            url,
            {
                "view": "calendar",
                "month": "2026-12",
            },
        )

        self.assertEqual(
            response.status_code,
            200,
        )

        self.assertEqual(
            response.context["calendar_task_count"],
            0,
        )

        self.assertTemplateUsed(
            response,
            "projects/_task_calendar.html",
        )

        self.assertContains(
            response,
            "No matching tasks this month",
        )

        self.assertContains(
            response,
            'name="month"',
        )

    def test_project_calendar_respects_access_grants(self):
        """Calendar controls must respect project permissions."""

        User = get_user_model()

        scoped_user = User.objects.create_user(
            username="calendar_permission_user",
        )

        group, _ = Group.objects.get_or_create(
            name="Authorized Faculty",
        )

        scoped_user.groups.add(group)

        grant = ProjectAccess.objects.create(
            project=self.project,
            user=scoped_user,
            access_level=ProjectAccess.AccessLevel.VIEWER,
        )

        self.client.force_login(scoped_user)

        url = reverse(
            "projects:project_detail",
            args=[self.project.pk],
        )

        parameters = {
            "view": "calendar",
            "month": self.task.due_date.strftime("%Y-%m"),
        }

        edit_url = reverse(
            "projects:task_update",
            args=[self.project.pk, self.task.pk],
        )

        # Viewer access permits reading, not modification.
        response = self.client.get(
            url,
            parameters,
        )

        self.assertEqual(response.status_code, 200)

        self.assertFalse(
            response.context["can_modify_tasks"]
        )

        self.assertContains(
            response,
            self.task.name,
        )

        self.assertNotContains(
            response,
            f'href="{edit_url}"',
        )

        self.assertEqual(
            self.client.get(edit_url).status_code,
            403,
        )

        # Contributor access permits task editing.
        grant.access_level = (
            ProjectAccess.AccessLevel.CONTRIBUTOR
        )

        grant.save(update_fields=["access_level"])

        response = self.client.get(
            url,
            parameters,
        )

        self.assertEqual(response.status_code, 200)

        self.assertTrue(
            response.context["can_modify_tasks"]
        )

        self.assertContains(
            response,
            f'href="{edit_url}"',
        )

        # Revoking the grant removes Calendar access.
        grant.delete()

        response = self.client.get(
            url,
            parameters,
        )

        self.assertEqual(
            response.status_code,
            404,
        )

    def test_project_calendar_validates_requested_month(self):
        """Month navigation must handle invalid and boundary dates."""

        url = reverse(
            "projects:project_detail",
            args=[self.project.pk],
        )

        cases = (
            ("2026-12", date(2026, 12, 1),
             "2026-11", "2027-01"),

            ("2027-01", date(2027, 1, 1),
             "2026-12", "2027-02"),

            ("0001-01", date(1, 1, 1),
             None, "0001-02"),

            ("9999-12", date(9999, 12, 1),
             "9999-11", None),
        )

        for month, expected_date, previous, following in cases:

            with self.subTest(month=month):

                response = self.client.get(
                    url,
                    {
                        "view": "calendar",
                        "month": month,
                    },
                )

                self.assertEqual(
                    response.status_code,
                    200,
                )

                self.assertEqual(
                    response.context["displayed_month"],
                    expected_date,
                )

                self.assertEqual(
                    response.context["previous_month"],
                    previous,
                )

                self.assertEqual(
                    response.context["next_month"],
                    following,
                )

        invalid_months = (
            "invalid",
            "2026-00",
            "2026-13",
            "2026-1",
            "0000-01",
            "10000-01",
            "x" * 1000,
        )

        for month in invalid_months:

            with self.subTest(month=month):

                response = self.client.get(
                    url,
                    {
                        "view": "calendar",
                        "month": month,
                    },
                )

                self.assertEqual(
                    response.status_code,
                    200,
                )

                self.assertEqual(
                    response.context["displayed_month"],
                    timezone.localdate().replace(day=1),
                )