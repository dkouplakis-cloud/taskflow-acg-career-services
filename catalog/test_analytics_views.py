
"""
Security and integration tests for TaskFlow business analytics.

Verify administrator authorization, HTTP method restrictions,
reporting filters, response accuracy, cache controls and
controlled error handling.
"""

from datetime import date, datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.db import DatabaseError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import UserProfile

from .analytics_services import get_analytics_data
from .models import Category, CatalogItem


class AnalyticsDataViewTests(TestCase):
    """
    Verify that business analytics are available exclusively
    to authorized, active application administrators.
    """

    TODAY = date(2026, 11, 30)
    START = date(2026, 11, 1)
    END = date(2026, 11, 30)

    @classmethod
    def setUpTestData(cls):
        """Create isolated accounts and catalogue fixtures."""

        User = get_user_model()

        def create_account(username, role, **extra_fields):

            user = User.objects.create_user(
                username=username,
                email=f"{username}@example.com",
                **extra_fields,
            )

            UserProfile.objects.update_or_create(
                user=user,
                defaults={"role": role},
            )

            return user

        cls.admin = create_account(
            "analytics_admin",
            UserProfile.Role.ADMIN,
        )

        cls.regular_user = create_account(
            "analytics_regular",
            UserProfile.Role.REGULAR,
        )

        cls.power_user = create_account(
            "analytics_power",
            UserProfile.Role.POWER,
        )

        cls.workspace_staff = create_account(
            "analytics_workspace_staff",
            UserProfile.Role.POWER,
        )

        staff_group, _ = Group.objects.get_or_create(
            name="Career Services Staff"
        )

        cls.workspace_staff.groups.add(staff_group)

        # Django superuser privileges must not bypass
        # the application's administrator role policy.
        cls.superuser = create_account(
            "analytics_superuser",
            UserProfile.Role.REGULAR,
            is_staff=True,
            is_superuser=True,
        )

        cls.inactive_admin = create_account(
            "analytics_inactive_admin",
            UserProfile.Role.ADMIN,
            is_active=False,
        )

        # Create separate categories to test report scoping.
        cls.category_a = Category.objects.create(
            name="Career Workshops",
            slug="career-workshops",
        )

        cls.category_b = Category.objects.create(
            name="Employer Events",
            slug="employer-events",
        )

        cls.child_category = Category.objects.create(
            name="Application Preparation",
            slug="application-preparation",
            parent=cls.category_a,
        )

        cls.item_a = CatalogItem.objects.create(
            name="CV Workshop",
            slug="cv-workshop",
            description="Test workshop.",
            category=cls.child_category,
            image="catalog/items/test-a.jpg",
            price="0.00",
        )

        cls.item_b = CatalogItem.objects.create(
            name="Employer Networking",
            slug="employer-networking",
            description="Test employer event.",
            category=cls.category_b,
            image="catalog/items/test-b.jpg",
            price="20.00",
        )

        # Assign deterministic creation timestamps.
        CatalogItem.objects.filter(
            pk__in=[cls.item_a.pk, cls.item_b.pk]
        ).update(
            created_at=datetime(
                2026,
                11,
                15,
                12,
                0,
                tzinfo=ZoneInfo("Europe/Athens"),
            )
        )

    def setUp(self):
        """Initialize the endpoint and fixed reporting date."""

        self.url = reverse(
            "catalog_management:analytics_data"
        )

        self.enterContext(
            timezone.override(
                ZoneInfo("Europe/Athens")
            )
        )

        self.enterContext(
            patch(
                "catalog.analytics_forms.timezone.localdate",
                return_value=self.TODAY,
            )
        )

    def login_as_admin(self):
        """Authenticate the application administrator."""

        self.client.force_login(self.admin)

    # ==================================================
    # AUTHORIZATION
    # ==================================================

    def test_active_administrator_can_access_analytics(self):

        self.login_as_admin()

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            response["Content-Type"],
            "application/json",
        )

        self.assertEqual(
            response.json()["catalogue"]["total_items"],
            2,
        )

    def test_anonymous_visitor_is_redirected_to_login(self):

        with patch(
            "catalog.analytics_views.get_analytics_data"
        ) as service:

            response = self.client.get(self.url)

            self.assertEqual(response.status_code, 302)
            self.assertIn("next=", response.url)

            service.assert_not_called()

    def test_regular_user_is_denied(self):

        self.client.force_login(self.regular_user)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 403)

    def test_privileged_user_is_denied(self):

        self.client.force_login(self.power_user)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 403)

    def test_workspace_staff_without_admin_role_is_denied(self):

        self.client.force_login(self.workspace_staff)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 403)

    def test_superuser_without_application_admin_role_is_denied(self):

        self.client.force_login(self.superuser)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 403)

    def test_inactive_administrator_cannot_access_analytics(self):

        self.client.force_login(self.inactive_admin)

        with patch(
            "catalog.analytics_views.get_analytics_data"
        ) as service:

            response = self.client.get(self.url)

            # Authentication middleware may invalidate
            # the session before the view is reached.
            self.assertIn(
                response.status_code,
                (302, 403),
            )

            service.assert_not_called()

    def test_revoked_administrator_role_is_enforced(self):

        self.login_as_admin()

        self.assertEqual(
            self.client.get(self.url).status_code,
            200,
        )

        # Deliberately change the role in the test database
        # to verify authorization on a subsequent request.
        UserProfile.objects.filter(
            user=self.admin
        ).update(
            role=UserProfile.Role.REGULAR
        )

        with patch(
            "catalog.analytics_views.get_analytics_data"
        ) as service:

            response = self.client.get(self.url)

            self.assertEqual(response.status_code, 403)

            service.assert_not_called()

    def test_forged_authorization_parameters_do_not_grant_access(self):

        self.client.force_login(self.regular_user)

        with patch(
            "catalog.analytics_views.get_analytics_data"
        ) as service:

            response = self.client.get(
                self.url,
                {
                    "user_id": self.admin.pk,
                    "role": "admin",
                    "is_superuser": "true",
                },
            )

            self.assertEqual(response.status_code, 403)

            service.assert_not_called()

    # ==================================================
    # HTTP METHOD RESTRICTIONS
    # ==================================================

    def test_head_request_is_supported(self):

        self.login_as_admin()

        response = self.client.head(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"")

    def test_unsupported_http_methods_are_rejected(self):

        self.login_as_admin()

        for method in (
            "POST",
            "PUT",
            "PATCH",
            "DELETE",
        ):

            with self.subTest(method=method):

                with patch(
                    "catalog.analytics_views.get_analytics_data"
                ) as service:

                    response = self.client.generic(
                        method,
                        self.url,
                    )

                    self.assertEqual(
                        response.status_code,
                        405,
                    )

                    allowed_methods = {
                        value.strip()
                        for value in response["Allow"].split(",")
                    }

                    self.assertEqual(
                        allowed_methods,
                        {"GET", "HEAD"},
                    )

                    service.assert_not_called()

    # ==================================================
    # FILTER VALIDATION AND RESPONSE ACCURACY
    # ==================================================

    def test_default_reporting_period(self):

        self.login_as_admin()

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            response.json()["filters"],
            {
                "start_date": "2026-11-01",
                "end_date": "2026-11-30",
                "category": "",
                "reporting_days": 30,
            },
        )

    def test_parent_category_filter_includes_descendants(self):

        self.login_as_admin()

        response = self.client.get(
            self.url,
            {"category": self.category_a.slug},
        )

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            response.json()["catalogue"]["total_items"],
            1,
        )

        self.assertEqual(
            response.json()["catalogue"]["free_items"],
            1,
        )

    def test_date_range_filter_is_applied(self):

        self.login_as_admin()

        response = self.client.get(
            self.url,
            {
                "start_date": "2026-11-14",
                "end_date": "2026-11-16",
            },
        )

        self.assertEqual(response.status_code, 200)

        data = response.json()

        self.assertEqual(
            data["filters"]["reporting_days"],
            3,
        )

        self.assertEqual(
            data["catalogue"]["new_items"],
            2,
        )

        self.assertEqual(
            len(data["orders"]["daily_orders"]),
            3,
        )

        self.assertEqual(
            len(data["engagement"]["daily_engagement"]),
            3,
        )

    def test_invalid_date_returns_controlled_json_error(self):

        self.login_as_admin()

        with patch(
            "catalog.analytics_views.get_analytics_data"
        ) as service:

            response = self.client.get(
                self.url,
                {
                    "start_date": "invalid-date",
                    "end_date": "2026-11-30",
                },
            )

            self.assertEqual(response.status_code, 400)

            self.assertIn(
                "start_date",
                response.json()["errors"],
            )

            service.assert_not_called()

    def test_duplicate_parameters_are_rejected(self):

        self.login_as_admin()

        response = self.client.get(
            self.url,
            {
                "category": [
                    self.category_a.slug,
                    self.category_b.slug,
                ],
            },
        )

        self.assertEqual(response.status_code, 400)

        self.assertIn(
            "category",
            response.json()["errors"],
        )

    def test_invalid_category_is_not_reflected_in_response(self):

        self.login_as_admin()

        invalid_category = "PRIVATE_INVALID_CATEGORY_TEST"

        response = self.client.get(
            self.url,
            {"category": invalid_category},
        )

        self.assertEqual(response.status_code, 400)

        self.assertEqual(
            response.json()["errors"]["category"],
            ["Select a valid catalogue category."],
        )

        self.assertNotContains(
            response,
            invalid_category,
            status_code=400,
        )

    def test_unknown_account_parameters_do_not_change_report(self):

        self.login_as_admin()

        original = self.client.get(self.url)

        manipulated = self.client.get(
            self.url,
            {
                "user_id": self.regular_user.pk,
                "account_id": self.power_user.pk,
                "role": "regular",
            },
        )

        self.assertEqual(original.status_code, 200)
        self.assertEqual(manipulated.status_code, 200)

        self.assertEqual(
            original.json(),
            manipulated.json(),
        )

    def test_endpoint_matches_shared_aggregation_service(self):

        self.login_as_admin()

        response = self.client.get(
            self.url,
            {
                "start_date": self.START.isoformat(),
                "end_date": self.END.isoformat(),
                "category": self.category_a.slug,
            },
        )

        expected = get_analytics_data(
            start_date=self.START,
            end_date=self.END,
            category=self.category_a.slug,
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), expected)

    # ==================================================
    # CACHE CONTROLS
    # ==================================================

    def test_successful_response_is_private_and_not_cached(self):

        self.login_as_admin()

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)

        cache_control = response["Cache-Control"]

        for directive in (
            "private",
            "no-cache",
            "no-store",
            "max-age=0",
        ):

            self.assertIn(
                directive,
                cache_control,
            )

    def test_validation_error_is_not_cached(self):

        self.login_as_admin()

        response = self.client.get(
            self.url,
            {"category": "missing-category"},
        )

        self.assertEqual(response.status_code, 400)

        self.assertIn(
            "no-store",
            response["Cache-Control"],
        )

    # ==================================================
    # CONTROLLED FAILURE HANDLING
    # ==================================================

    def test_database_failure_returns_safe_service_unavailable(self):

        self.login_as_admin()

        with patch(
            "catalog.analytics_views.get_analytics_data",
            side_effect=DatabaseError(
                "PRIVATE_DATABASE_ERROR"
            ),
        ):

            with self.assertLogs(
                "catalog.analytics_views",
                level="ERROR",
            ):

                response = self.client.get(self.url)

        self.assertEqual(response.status_code, 503)

        self.assertEqual(
            response.json(),
            {
                "error": (
                    "Analytics are temporarily unavailable. "
                    "Please try again."
                ),
            },
        )

        self.assertNotContains(
            response,
            "PRIVATE_DATABASE_ERROR",
            status_code=503,
        )

        self.assertIn(
            "no-store",
            response["Cache-Control"],
        )

    def test_service_validation_failure_returns_safe_error(self):

        self.login_as_admin()

        with patch(
            "catalog.analytics_views.get_analytics_data",
            side_effect=ValidationError(
                "PRIVATE_VALIDATION_DETAILS"
            ),
        ):

            response = self.client.get(self.url)

        self.assertEqual(response.status_code, 400)

        self.assertNotContains(
            response,
            "PRIVATE_VALIDATION_DETAILS",
            status_code=400,
        )

    # ==================================================
    # RESPONSE PRIVACY
    # ==================================================

    def test_response_does_not_expose_account_details(self):

        self.login_as_admin()

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)

        for user in (
            self.admin,
            self.regular_user,
            self.power_user,
            self.workspace_staff,
            self.superuser,
            self.inactive_admin,
        ):

            self.assertNotContains(
                response,
                user.username,
            )

            self.assertNotContains(
                response,
                user.email,
            )