
"""
Regression tests for permission-aware project workspaces.

Verify that project and task management controls reflect
server-side authorization policies and that direct requests
cannot bypass project access restrictions.
"""

from datetime import timedelta
from core.models import TeamMember
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from projects.models import Project, ProjectAccess
from tasks.models import Task


class WorkspaceInterfacePermissionTests(TestCase):
    """
    Verify interface and endpoint authorization for staff,
    project contributors, viewers and ordinary students.
    """

    @classmethod
    def setUpTestData(cls):
        """Create isolated users, projects and task fixtures."""

        User = get_user_model()

        # Keep application roles independent from
        # internal workspace authorization.
        cls.staff = User.objects.create_user(
            username="workspace_ui_staff"
        )

        cls.contributor = User.objects.create_user(
            username="workspace_ui_contributor"
        )

        cls.viewer = User.objects.create_user(
            username="workspace_ui_viewer"
        )

        cls.student = User.objects.create_user(
            username="workspace_ui_student"
        )

        staff_group, _ = Group.objects.get_or_create(
            name="Career Services Staff"
        )

        faculty_group, _ = Group.objects.get_or_create(
            name="Authorized Faculty"
        )

        assistant_group, _ = Group.objects.get_or_create(
            name="Career Services Student Assistants"
        )

        cls.staff.groups.add(staff_group)
        cls.contributor.groups.add(assistant_group)
        cls.viewer.groups.add(faculty_group)

        deadline = timezone.localdate() + timedelta(days=30)

        # A project accessible to the scoped test accounts.
        cls.project = Project.objects.create(
            name="Authorized Workshop Project",
            description="Workspace permission test project.",
            owner=cls.staff,
            deadline=deadline,
        )

        # A project without tasks for empty-state testing.
        cls.empty_project = Project.objects.create(
            name="Empty Workshop Project",
            owner=cls.staff,
            deadline=deadline,
        )

        # A separate project that scoped members
        # must never access without an explicit grant.
        cls.restricted_project = Project.objects.create(
            name="Restricted Internal Project",
            owner=cls.staff,
            deadline=deadline,
        )

        # Grant different access levels to the same projects.
        for project in (cls.project, cls.empty_project):

            ProjectAccess.objects.create(
                project=project,
                user=cls.contributor,
                access_level="contributor",
            )

            ProjectAccess.objects.create(
                project=project,
                user=cls.viewer,
                access_level="viewer",
            )

        cls.task = Task.objects.create(
            project=cls.project,
            name="Prepare workshop materials",
            description="Prepare resources for students.",
            status=Task.Status.PENDING,
            priority=Task.Priority.HIGH,
            due_date=deadline,
        )

        cls.second_task = Task.objects.create(
            project=cls.project,
            name="Review participant feedback",
            status=Task.Status.PENDING,
            priority=Task.Priority.MEDIUM,
            due_date=deadline,
        )

        cls.restricted_task = Task.objects.create(
            project=cls.restricted_project,
            name="Confidential internal activity",
            status=Task.Status.PENDING,
            due_date=deadline,
        )

    def project_url(self, project, action="project_detail"):
        """Resolve a project-level endpoint."""

        return reverse(
            f"projects:{action}",
            args=[project.pk],
        )

    def task_url(self, project, task, action):
        """Resolve a task-level endpoint."""

        return reverse(
            f"projects:{action}",
            args=[project.pk, task.pk],
        )

    def assert_workspace_controls(
        self,
        response,
        *,
        can_manage_project,
        can_modify_tasks,
    ):
        """
        Verify actual rendered controls rather than
        relying exclusively on template context values.
        """

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            response.context["can_manage_project"],
            can_manage_project,
        )

        self.assertEqual(
            response.context["can_modify_tasks"],
            can_modify_tasks,
        )

        # Staff-only project management controls.
        project_controls = (
            "tf-pw-edit-project",
            "tf-pw-manage-team",
        )

        # Controls reserved for users with task
        # modification permissions.
        task_controls = (
            "tf-tasklist-create",
            "tf-tasklist-edit",
            "tf-tasklist-complete-form",
            "tf-tasklist-delete-trigger",
            'id="tf-task-delete-dialog"',
            'data-label="Actions"',
            "js/task-delete.js",
        )

        for control in project_controls:

            if can_manage_project:
                self.assertContains(response, control)
            else:
                self.assertNotContains(response, control)

        for control in task_controls:

            if can_modify_tasks:
                self.assertContains(response, control)
            else:
                self.assertNotContains(response, control)

        # Read-only functionality remains available
        # regardless of task modification permissions.
        self.assertContains(
            response,
            'id="task-search"',
        )

        self.assertContains(
            response,
            'id="task-status-filter"',
        )

        self.assertContains(
            response,
            "js/task-filters.js",
        )

        self.assertContains(
            response,
            self.task.name,
        )

        # Ensure confidential tasks are never exposed.
        self.assertNotContains(
            response,
            self.restricted_task.name,
        )

    def test_staff_workspace_displays_all_management_controls(self):
        """Staff retain full project and task management."""

        self.client.force_login(self.staff)

        response = self.client.get(
            self.project_url(self.project)
        )

        self.assert_workspace_controls(
            response,
            can_manage_project=True,
            can_modify_tasks=True,
        )

    def test_contributor_workspace_displays_only_task_controls(self):
        """Contributors cannot manage project information."""

        self.client.force_login(self.contributor)

        response = self.client.get(
            self.project_url(self.project)
        )

        self.assert_workspace_controls(
            response,
            can_manage_project=False,
            can_modify_tasks=True,
        )

    def test_viewer_workspace_is_read_only(self):
        """Viewers retain read access without editing controls."""

        self.client.force_login(self.viewer)

        response = self.client.get(
            self.project_url(self.project)
        )

        self.assert_workspace_controls(
            response,
            can_manage_project=False,
            can_modify_tasks=False,
        )

        self.assertContains(response, "read-only")

        self.assertNotContains(
            response,
            self.project_url(
                self.project,
                "task_create",
            ),
        )

        for action in (
            "task_update",
            "task_complete",
            "task_delete",
        ):

            self.assertNotContains(
                response,
                self.task_url(
                    self.project,
                    self.task,
                    action,
                ),
            )

    def test_filtered_results_preserve_workspace_permissions(self):
        """
        Server-rendered HTML returned to live task filtering
        must retain the user's modification restrictions.
        """

        permission_cases = (
            (self.staff, True, True),
            (self.contributor, False, True),
            (self.viewer, False, False),
        )

        for user, manage_project, modify_tasks in permission_cases:

            with self.subTest(username=user.username):

                self.client.force_login(user)

                response = self.client.get(
                    self.project_url(self.project),
                    data={
                        "q": "Prepare workshop",
                        "status": "pending",
                        "priority": "high",
                    },
                    HTTP_X_REQUESTED_WITH="XMLHttpRequest",
                )

                self.assert_workspace_controls(
                    response,
                    can_manage_project=manage_project,
                    can_modify_tasks=modify_tasks,
                )

                self.assertEqual(
                    response.context["visible_task_count"],
                    1,
                )

                self.assertNotContains(
                    response,
                    self.second_task.name,
                )

    def test_empty_project_creation_controls_follow_permissions(self):
        """
        Empty projects must not invite read-only users
        to perform unauthorized task creation.
        """

        for user, can_create in (
            (self.staff, True),
            (self.contributor, True),
            (self.viewer, False),
        ):

            with self.subTest(username=user.username):

                self.client.force_login(user)

                response = self.client.get(
                    self.project_url(self.empty_project)
                )

                self.assertEqual(response.status_code, 200)

                self.assertContains(
                    response,
                    "No tasks yet",
                )

                if can_create:

                    self.assertContains(
                        response,
                        "Create First Task",
                    )

                else:

                    self.assertNotContains(
                        response,
                        "Create First Task",
                    )

                    self.assertNotContains(
                        response,
                        "tf-tasklist-create",
                    )

                    self.assertNotContains(
                        response,
                        'id="tf-task-delete-dialog"',
                    )

    def test_viewer_cannot_modify_tasks_through_direct_requests(self):
        """
        Hidden controls must be backed by actual
        server-side authorization checks.
        """

        self.client.force_login(self.viewer)

        initial_task_count = Task.objects.count()

        create_url = self.project_url(
            self.project,
            "task_create",
        )

        edit_url = self.task_url(
            self.project,
            self.task,
            "task_update",
        )

        for url in (create_url, edit_url):

            with self.subTest(url=url):

                self.assertEqual(
                    self.client.get(url).status_code,
                    403,
                )

                self.assertEqual(
                    self.client.post(url, {}).status_code,
                    403,
                )

        for action in ("task_complete", "task_delete"):

            url = self.task_url(
                self.project,
                self.task,
                action,
            )

            self.assertEqual(
                self.client.post(url, {}).status_code,
                403,
            )

        # Verify that the rejected requests did not
        # alter or remove existing task records.
        self.task.refresh_from_db()

        self.assertEqual(
            self.task.status,
            Task.Status.PENDING,
        )

        self.assertEqual(
            Task.objects.count(),
            initial_task_count,
        )

    def test_scoped_members_cannot_edit_project_information(self):
        """
        Neither contributors nor viewers may manage
        the project itself through direct requests.
        """

        url = self.project_url(
            self.project,
            "project_update",
        )

        for user in (self.contributor, self.viewer):

            with self.subTest(username=user.username):

                self.client.force_login(user)

                self.assertEqual(
                    self.client.get(url).status_code,
                    403,
                )

                self.assertEqual(
                    self.client.post(url, {}).status_code,
                    403,
                )

    def test_contributor_can_modify_tasks_in_assigned_project(self):
        """
        Preserve legitimate contributor permissions,
        including the existing task deletion policy.
        """

        self.client.force_login(self.contributor)

        self.assertEqual(
            self.client.get(
                self.project_url(
                    self.project,
                    "task_create",
                )
            ).status_code,
            200,
        )

        self.assertEqual(
            self.client.get(
                self.task_url(
                    self.project,
                    self.task,
                    "task_update",
                )
            ).status_code,
            200,
        )

        response = self.client.post(
            self.task_url(
                self.project,
                self.task,
                "task_complete",
            )
        )

        self.assertRedirects(
            response,
            self.project_url(self.project),
            fetch_redirect_response=False,
        )

        self.task.refresh_from_db()

        self.assertEqual(
            self.task.status,
            Task.Status.COMPLETED,
        )

        response = self.client.post(
            self.task_url(
                self.project,
                self.task,
                "task_delete",
            )
        )

        self.assertRedirects(
            response,
            self.project_url(self.project),
            fetch_redirect_response=False,
        )

        self.assertFalse(
            Task.objects.filter(
                pk=self.task.pk
            ).exists()
        )

        self.assertTrue(
            Task.objects.filter(
                pk=self.restricted_task.pk
            ).exists()
        )

    def test_scoped_members_cannot_access_unassigned_projects(self):
        """Explicit project access grants remain mandatory."""

        for user in (self.contributor, self.viewer):

            with self.subTest(username=user.username):

                self.client.force_login(user)

                self.assertEqual(
                    self.client.get(
                        self.project_url(
                            self.restricted_project
                        )
                    ).status_code,
                    404,
                )

                self.assertEqual(
                    self.client.get(
                        self.project_url(
                            self.restricted_project,
                            "task_create",
                        )
                    ).status_code,
                    404,
                )

                self.assertEqual(
                    self.client.post(
                        self.task_url(
                            self.restricted_project,
                            self.restricted_task,
                            "task_delete",
                        )
                    ).status_code,
                    404,
                )

        self.assertTrue(
            Task.objects.filter(
                pk=self.restricted_task.pk
            ).exists()
        )

    def test_general_student_cannot_access_internal_workspace(self):
        """
        Regular student accounts without workspace
        authorization cannot access internal projects.
        """

        self.client.force_login(self.student)

        self.assertEqual(
            self.client.get(
                self.project_url(self.project)
            ).status_code,
            403,
        )

        self.assertEqual(
            self.client.get(
                self.project_url(
                    self.project,
                    "task_create",
                )
            ).status_code,
            403,
        )

        self.assertEqual(
            self.client.post(
                self.task_url(
                    self.project,
                    self.task,
                    "task_delete",
                )
            ).status_code,
            403,
        )

    def test_contributor_cannot_modify_task_from_another_project(self):
        """
        A valid project grant must not authorize tasks
        belonging to a different project.
        """

        self.client.force_login(self.contributor)

        # Combine an authorized project ID with the ID
        # of a task belonging to an unauthorized project.
        edit_url = self.task_url(
            self.project,
            self.restricted_task,
            "task_update",
        )

        self.assertEqual(
            self.client.get(edit_url).status_code,
            404,
        )

        self.assertEqual(
            self.client.post(edit_url, {}).status_code,
            404,
        )

        for action in ("task_complete", "task_delete"):

            response = self.client.post(
                self.task_url(
                    self.project,
                    self.restricted_task,
                    action,
                )
            )

            self.assertEqual(response.status_code, 404)

        self.restricted_task.refresh_from_db()

        self.assertEqual(
            self.restricted_task.status,
            Task.Status.PENDING,
        )

    def test_viewer_analytics_links_to_read_only_project(self):
        """
        Viewers must be able to navigate from Analytics
        without being directed to forbidden task edit forms.
        """

        # Use an active member from the seeded team directory.
        member = TeamMember.objects.filter(
            is_active=True
        ).first()

        self.assertIsNotNone(member)

        # Include the task in both direct assignment
        # and project management workload sections.
        self.project.project_manager = member

        self.project.save(
            update_fields=["project_manager"]
        )

        self.task.assignee = member

        self.task.save(
            update_fields=["assignee"]
        )

        self.client.force_login(self.viewer)

        response = self.client.get(
            reverse("projects:analytics")
        )

        self.assertEqual(response.status_code, 200)

        self.assertContains(
            response,
            self.task.name,
        )

        # The first task appears in both workload sections,
        # while the second task is overseen by the manager.
        self.assertContains(
            response,
            f'href="{self.project_url(self.project)}"',
            count=3,
        )

        # Verify the first task's read-only navigation
        # in both direct assignment and overseen sections.
        self.assertContains(
            response,
            f'aria-label="View project for task: {self.task.name}"',
            count=2,
        )

        # The second task appears only in overseen tasks.
        self.assertContains(
            response,
            f'aria-label="View project for task: {self.second_task.name}"',
            count=1,
        )

        # Neither task may expose an editing endpoint.
        self.assertNotContains(
            response,
            self.task_url(
                self.project,
                self.second_task,
                "task_update",
            ),
        )

        self.assertNotContains(
            response,
            self.task_url(
                self.project,
                self.task,
                "task_update",
            ),
        )

        self.assertNotContains(
            response,
            self.restricted_task.name,
        )

    def test_analytics_respects_mixed_project_permissions(self):
        """
        Contributor permissions in one project must not
        authorize task modifications in another project
        where the same user has only Viewer access.
        """

        member = TeamMember.objects.filter(
            is_active=True
        ).first()

        self.assertIsNotNone(member)

        # Give the contributor read-only access
        # to a second project.
        ProjectAccess.objects.create(
            project=self.restricted_project,
            user=self.contributor,
            access_level="viewer",
        )

        # Include tasks from both projects in the
        # same team member's workload.
        for project in (
            self.project,
            self.restricted_project,
        ):

            project.project_manager = member

            project.save(
                update_fields=["project_manager"]
            )

        for task in (
            self.task,
            self.restricted_task,
        ):

            task.assignee = member

            task.save(
                update_fields=["assignee"]
            )

        self.client.force_login(self.contributor)

        response = self.client.get(
            reverse("projects:analytics")
        )

        self.assertEqual(response.status_code, 200)

        # The contributor may edit the first project's task.
        editable_url = self.task_url(
            self.project,
            self.task,
            "task_update",
        )

        self.assertContains(
            response,
            f'href="{editable_url}"',
            count=2,
        )

        # The second project's task remains visible,
        # but must link to its read-only workspace.
        self.assertContains(
            response,
            self.restricted_task.name,
        )

        readonly_url = self.project_url(
            self.restricted_project
        )

        self.assertContains(
            response,
            f'href="{readonly_url}"',
            count=2,
        )

        forbidden_edit_url = self.task_url(
            self.restricted_project,
            self.restricted_task,
            "task_update",
        )

        self.assertNotContains(
            response,
            forbidden_edit_url,
        )

        # Independently verify endpoint authorization.
        self.assertEqual(
            self.client.get(editable_url).status_code,
            200,
        )

        self.assertEqual(
            self.client.get(
                forbidden_edit_url
            ).status_code,
            403,
        )