
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse

from projects.models import Project, ProjectAccess


class ProjectCreationPermissionTests(TestCase):
    """
    Verify that project creation controls and endpoints
    are restricted to authorized Career Services staff.

    Scoped workspace membership must not grant
    project creation authority.
    """

    @classmethod
    def setUpTestData(cls):
        User = get_user_model()

        # Create representative workspace accounts.
        cls.staff = User.objects.create_user(
            username="creation_permission_staff"
        )

        cls.faculty = User.objects.create_user(
            username="creation_permission_faculty"
        )

        cls.assistant = User.objects.create_user(
            username="creation_permission_assistant"
        )

        cls.student = User.objects.create_user(
            username="creation_permission_student"
        )

        # Retrieve the existing workspace groups.
        staff_group, _ = Group.objects.get_or_create(
            name="Career Services Staff"
        )

        faculty_group, _ = Group.objects.get_or_create(
            name="Authorized Faculty"
        )

        assistant_group, _ = Group.objects.get_or_create(
            name="Career Services Student Assistants"
        )

        # Assign independent workspace memberships.
        cls.staff.groups.add(staff_group)
        cls.faculty.groups.add(faculty_group)
        cls.assistant.groups.add(assistant_group)

    def setUp(self):
        # Resolve application URLs through their namespace.
        self.list_url = reverse(
            "projects:project_list"
        )

        self.create_url = reverse(
            "projects:project_create"
        )

        self.creation_link = (
            f'href="{self.create_url}"'
        )

    def test_staff_retains_project_creation_controls(self):
        # Authorized staff retain their creation actions
        # and the staff-specific empty portfolio.
        self.client.force_login(self.staff)

        response = self.client.get(self.list_url)

        self.assertEqual(response.status_code, 200)

        self.assertTrue(
            response.context["can_manage_projects"]
        )

        self.assertContains(
            response,
            self.creation_link
        )

        self.assertContains(
            response,
            "Start with your first project"
        )

        self.assertNotContains(
            response,
            "No projects assigned yet"
        )

        # Staff must also be authorized to access
        # the project creation form.
        response = self.client.get(self.create_url)

        self.assertEqual(response.status_code, 200)

    def test_scoped_members_see_permission_aware_empty_state(self):
        # Create a confidential project without granting
        # either scoped workspace member access.
        Project.objects.create(
            owner=self.staff,
            name="Confidential Unassigned Project"
        )

        for account in (self.faculty, self.assistant):

            with self.subTest(account=account.username):

                self.client.force_login(account)

                response = self.client.get(self.list_url)

                self.assertEqual(
                    response.status_code,
                    200
                )

                self.assertFalse(
                    response.context["can_manage_projects"]
                )

                self.assertContains(
                    response,
                    "No projects assigned yet"
                )

                self.assertNotContains(
                    response,
                    self.creation_link
                )

                self.assertNotContains(
                    response,
                    "Start with your first project"
                )

                self.assertNotContains(
                    response,
                    "Confidential Unassigned Project"
                )

                self.assertEqual(
                    len(response.context["projects"]),
                    0
                )

    def test_assigned_projects_do_not_grant_creation_authority(self):
        # Establish explicit project-level permissions.
        assigned_project = Project.objects.create(
            owner=self.staff,
            name="Authorized Assigned Project"
        )

        Project.objects.create(
            owner=self.staff,
            name="Restricted Internal Project"
        )

        ProjectAccess.objects.create(
            project=assigned_project,
            user=self.faculty,
            access_level=ProjectAccess.AccessLevel.VIEWER
        )

        ProjectAccess.objects.create(
            project=assigned_project,
            user=self.assistant,
            access_level=ProjectAccess.AccessLevel.CONTRIBUTOR
        )

        # Neither Viewer nor Contributor access permits
        # creation of additional organizational projects.
        for account in (self.faculty, self.assistant):

            with self.subTest(account=account.username):

                self.client.force_login(account)

                response = self.client.get(self.list_url)

                self.assertEqual(
                    response.status_code,
                    200
                )

                self.assertFalse(
                    response.context["can_manage_projects"]
                )

                self.assertContains(
                    response,
                    "Authorized Assigned Project"
                )

                self.assertNotContains(
                    response,
                    "Restricted Internal Project"
                )

                self.assertNotContains(
                    response,
                    self.creation_link
                )

                self.assertEqual(
                    len(response.context["projects"]),
                    1
                )

    def test_unauthorized_project_creation_requests_are_blocked(self):
        # Direct URL access and manipulated POST requests
        # must be rejected independently of the interface.
        original_count = Project.objects.count()

        for account in (
            self.faculty,
            self.assistant,
            self.student,
        ):

            with self.subTest(account=account.username):

                self.client.force_login(account)

                response = self.client.get(
                    self.create_url
                )

                self.assertEqual(
                    response.status_code,
                    403
                )

                response = self.client.post(
                    self.create_url,
                    {
                        "name": "Unauthorized Project",
                        "description": "Permission test.",
                        "status": "active",
                        "owner": self.staff.pk,
                    }
                )

                self.assertEqual(
                    response.status_code,
                    403
                )

                self.assertEqual(
                    Project.objects.count(),
                    original_count
                )

    def test_regular_student_cannot_access_internal_projects(self):
        # General students without workspace membership
        # must not access the internal project directory.
        self.client.force_login(self.student)

        response = self.client.get(self.list_url)

        self.assertEqual(response.status_code, 403)