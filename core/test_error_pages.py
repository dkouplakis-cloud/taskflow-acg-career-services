"""
Production-mode regression tests for branded error responses.

Verify HTTP semantics, confidentiality, recovery navigation
and independence from request-dependent application context.
"""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.http import Http404
from django.templatetags.static import static
from django.test import Client, RequestFactory, TestCase
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from core.error_views import page_not_found
from core.models import TeamMember
from projects.models import Project


@override_settings(
    DEBUG=False,
    ALLOWED_HOSTS=["testserver"],
)
class CustomErrorPageTests(TestCase):

    @classmethod
    def setUpTestData(cls):

        User = get_user_model()

        cls.student = User.objects.create_user(
            username="private_error_test_student",
            password="ErrorTestPassword!123",
        )

        cls.staff_user = User.objects.create_user(
            username="error_test_staff",
            password="ErrorTestPassword!123",
        )

        cls.scoped_user = User.objects.create_user(
            username="error_test_assistant",
            password="ErrorTestPassword!123",
        )

        staff_group, _ = Group.objects.get_or_create(
            name="Career Services Staff"
        )

        scoped_group, _ = Group.objects.get_or_create(
            name="Career Services Student Assistants"
        )

        cls.staff_user.groups.add(staff_group)
        cls.scoped_user.groups.add(scoped_group)

        manager = TeamMember.objects.filter(
            is_active=True
        ).first()

        if manager is None:
            raise AssertionError(
                "Expected an active seeded team member."
            )

        cls.project = Project.objects.create(
            name="Confidential Error Test Project",
            owner=cls.staff_user,
            project_manager=manager,
            deadline=(
                timezone.localdate()
                + timedelta(days=7)
            ),
        )

    def setUp(self):

        self.client = Client(
            enforce_csrf_checks=True,
        )

        self.missing_url = (
            "/taskflow-nonexistent-error-test-page/"
        )

    def test_anonymous_visitor_receives_branded_404(self):

        response = self.client.get(self.missing_url)

        self.assertEqual(response.status_code, 404)

        self.assertTemplateUsed(
            response,
            "404.html",
        )

        self.assertContains(
            response,
            "Page not found",
            status_code=404,
        )

        self.assertContains(
            response,
            "TaskFlow",
            status_code=404,
        )

        self.assertContains(
            response,
            "ACG Career Services",
            status_code=404,
        )

        self.assertNotContains(
            response,
            "Using the URLconf",
            status_code=404,
        )

    def test_authenticated_visitor_receives_generic_404(self):

        anonymous_response = self.client.get(
            self.missing_url
        )

        self.client.force_login(self.student)

        response = self.client.get(self.missing_url)

        self.assertEqual(response.status_code, 404)

        self.assertEqual(
            response.content,
            anonymous_response.content,
        )

        self.assertNotContains(
            response,
            self.student.username,
            status_code=404,
        )

    def test_untrusted_url_information_is_not_reflected(self):

        response = self.client.get(
            "/private-path-marker-82719/",
            {
                "message": "<script>alert(82719)</script>",
                "reference": "private-query-marker-82719",
            },
        )

        self.assertEqual(response.status_code, 404)

        for marker in (
            "private-path-marker-82719",
            "private-query-marker-82719",
            "alert(82719)",
        ):

            with self.subTest(marker=marker):

                self.assertNotContains(
                    response,
                    marker,
                    status_code=404,
                )

    def test_error_response_has_restrictive_cache_headers(self):

        response = self.client.get(self.missing_url)

        self.assertEqual(response.status_code, 404)

        cache_control = response.headers.get(
            "Cache-Control",
            "",
        )

        directives = {
            value.strip().lower()
            for value in cache_control.split(",")
        }

        for directive in (
            "no-cache",
            "no-store",
            "private",
            "max-age=0",
        ):

            with self.subTest(directive=directive):

                self.assertIn(
                    directive,
                    directives,
                )

        self.assertIn("Expires", response.headers)

    def test_recovery_navigation_and_assets_are_present(self):

        response = self.client.get(self.missing_url)

        expected_fragments = (
            f'href="{reverse("catalog:list")}"',
            f'href="{reverse("core:contact")}"',
            'href="#main-content"',
            'id="main-content"',
            'id="error-page-title"',
            'class="theme-toggle"',
            'name="robots" content="noindex"',
            f'href="{static("css/styles.css")}"',
            f'href="{static("css/error-pages.css")}"',
            f'src="{static("js/main.js")}"',
        )

        for fragment in expected_fragments:

            with self.subTest(fragment=fragment):

                self.assertContains(
                    response,
                    fragment,
                    status_code=404,
                )

        self.assertEqual(self.client.get(reverse("core:contact")).status_code, 200)

    def test_hidden_and_missing_projects_are_indistinguishable(self):

        self.client.force_login(self.scoped_user)

        protected_url = reverse(
            "projects:project_detail",
            kwargs={"project_id": self.project.pk},
        )

        missing_project_id = 2147483647

        self.assertFalse(
            Project.objects.filter(
                pk=missing_project_id
            ).exists()
        )

        missing_project_url = reverse(
            "projects:project_detail",
            kwargs={"project_id": missing_project_id},
        )

        protected_response = self.client.get(
            protected_url
        )

        missing_response = self.client.get(
            missing_project_url
        )

        self.assertEqual(
            protected_response.status_code,
            404,
        )

        self.assertEqual(
            missing_response.status_code,
            404,
        )

        self.assertEqual(
            protected_response.content,
            missing_response.content,
        )

        self.assertNotContains(
            protected_response,
            self.project.name,
            status_code=404,
        )

        self.assertTemplateUsed(
            protected_response,
            "404.html",
        )

    def test_handler_requires_no_database_queries(self):

        request = RequestFactory().get(
            self.missing_url
        )

        # A RequestFactory request has no authenticated
        # user or session middleware context by default.

        with self.assertNumQueries(0):

            response = page_not_found(
                request,
                Http404("confidential-exception-marker"),
            )

        self.assertEqual(response.status_code, 404)

        self.assertNotContains(
            response,
            "confidential-exception-marker",
            status_code=404,
        )

    def test_head_request_preserves_404_without_body(self):

        response = self.client.head(self.missing_url)

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.content, b"")
