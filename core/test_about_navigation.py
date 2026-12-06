from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse


class AboutNavigationTests(TestCase):

    @classmethod
    def setUpTestData(cls):

        User = get_user_model()

        cls.student = User.objects.create_user(
            username="about_navigation_student",
            email="about.student@example.com",
        )

        cls.workspace_member = User.objects.create_user(
            username="about_navigation_staff",
            email="about.staff@example.com",
        )

        group, _ = Group.objects.get_or_create(
            name="Career Services Staff"
        )

        cls.workspace_member.groups.add(group)

    def test_workspace_member_explores_projects(self):

        self.client.force_login(
            self.workspace_member
        )

        response = self.client.get(
            reverse("core:about")
        )

        self.assertEqual(
            response.status_code,
            200,
        )

        self.assertTrue(
            response.context["can_access_workspace"]
        )

        destination = reverse(
            "projects:project_list"
        )

        self.assertContains(
            response,
            (
                f'<a href="{destination}" '
                'class="primary-button">'
                'Explore TaskFlow</a>'
            ),
            html=True,
        )

        self.assertNotContains(
            response,
            'href="tasks.html"',
        )

        self.assertEqual(
            self.client.get(destination).status_code,
            200,
        )

    def test_regular_student_explores_catalogue(self):

        self.client.force_login(
            self.student
        )

        response = self.client.get(
            reverse("core:about")
        )

        self.assertEqual(
            response.status_code,
            200,
        )

        self.assertFalse(
            response.context["can_access_workspace"]
        )

        destination = reverse(
            "catalog:list"
        )

        self.assertContains(
            response,
            (
                f'<a href="{destination}" '
                'class="primary-button">'
                'Explore TaskFlow</a>'
            ),
            html=True,
        )

        self.assertNotContains(
            response,
            'href="tasks.html"',
        )

        self.assertEqual(
            self.client.get(destination).status_code,
            200,
        )
