"""
Security regression tests for internal analytics filters.

Verify malformed identifier handling while preserving
permission-scoped project retrieval.
"""

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import Client, TestCase
from django.urls import reverse

from projects.models import Project


class AnalyticsFilterSecurityTests(TestCase):

    @classmethod
    def setUpTestData(cls):

        cls.staff_user = (
            get_user_model().objects.create_user(
                username="analytics_security_staff",
                password="AnalyticsTestPassword!123",
            )
        )

        staff_group, _ = Group.objects.get_or_create(
            name="Career Services Staff"
        )

        cls.staff_user.groups.add(staff_group)

    def setUp(self):

        # Observe the actual HTTP response even when
        # an unexpected server exception occurs.
        self.client = Client(
            enforce_csrf_checks=True,
            raise_request_exception=False,
        )

        self.client.force_login(self.staff_user)

        self.url = reverse("projects:analytics")

    def test_missing_project_filter_is_accepted(self):

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)

    def test_empty_project_filter_is_accepted(self):

        response = self.client.get(
            self.url,
            {"project": ""},
        )

        self.assertEqual(response.status_code, 200)

    def test_non_numeric_project_identifier_is_rejected(self):

        response = self.client.get(
            self.url,
            {"project": "invalid"},
        )

        self.assertEqual(response.status_code, 400)

    def test_oversized_project_identifier_is_rejected(self):

        response = self.client.get(
            self.url,
            {"project": "9" * 10000},
        )

        self.assertEqual(response.status_code, 400)

    def test_duplicate_project_parameters_are_rejected(self):

        response = self.client.get(
            self.url,
            {"project": ["1", "2"]},
        )

        self.assertEqual(response.status_code, 400)

    def test_nonexistent_project_returns_not_found(self):

        project_id = 2147483647

        self.assertFalse(
            Project.objects.filter(
                pk=project_id
            ).exists()
        )

        response = self.client.get(
            self.url,
            {"project": str(project_id)},
        )

        self.assertEqual(response.status_code, 404)


    def create_security_project(self):

        from datetime import timedelta

        from django.utils import timezone
        from core.models import TeamMember

        manager = TeamMember.objects.filter(
            is_active=True
        ).first()

        self.assertIsNotNone(manager)

        return Project.objects.create(
            name="Analytics Security Project",
            owner=self.staff_user,
            project_manager=manager,
            deadline=(
                timezone.localdate()
                + timedelta(days=7)
            ),
        )

    def test_noncanonical_identifiers_are_rejected(self):

        invalid_values = (
            "0",
            "-1",
            "+1",
            "01",
            " 1",
            "1 ",
            "1.0",
            "\u0661",
            "\uff11",
        )

        for value in invalid_values:

            with self.subTest(value=value):

                response = self.client.get(
                    self.url,
                    {"project": value},
                )

                self.assertEqual(
                    response.status_code,
                    400,
                )

    def test_maximum_signed_identifier_is_accepted(self):

        project_id = 9223372036854775807

        self.assertFalse(
            Project.objects.filter(
                pk=project_id
            ).exists()
        )

        response = self.client.get(
            self.url,
            {"project": str(project_id)},
        )

        # Syntactically valid but nonexistent resource.
        self.assertEqual(response.status_code, 404)

    def test_identifier_above_signed_limit_is_rejected(self):

        response = self.client.get(
            self.url,
            {"project": "9223372036854775808"},
        )

        self.assertEqual(response.status_code, 400)

    def test_authorized_existing_project_is_selectable(self):

        project = self.create_security_project()

        response = self.client.get(
            self.url,
            {"project": str(project.pk)},
        )

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            response.context["selected_project"],
            project,
        )

    def test_ungranted_existing_project_returns_not_found(self):

        project = self.create_security_project()

        scoped_user = (
            get_user_model().objects.create_user(
                username="analytics_scoped_security_user",
                password="ScopedTestPassword!123",
            )
        )

        group, _ = Group.objects.get_or_create(
            name="Career Services Student Assistants"
        )

        scoped_user.groups.add(group)

        scoped_client = Client(
            enforce_csrf_checks=True,
            raise_request_exception=False,
        )

        scoped_client.force_login(scoped_user)

        # Verify workspace access without project access.
        response = scoped_client.get(self.url)

        self.assertEqual(response.status_code, 200)

        self.assertNotIn(
            project,
            response.context["projects"],
        )

        # Direct identifier manipulation must not
        # bypass project-specific authorization.
        response = scoped_client.get(
            self.url,
            {"project": str(project.pk)},
        )

        self.assertEqual(response.status_code, 404)
