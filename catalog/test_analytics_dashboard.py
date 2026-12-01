
"""
Regression tests for TaskFlow's administrator analytics dashboard.

Verify server-side authorization, reporting filters, rendered
statistics, privacy, cache protection, navigation and controlled
service failures using isolated test database records.
"""

from datetime import datetime, time, timedelta
from decimal import Decimal
from unittest.mock import patch
from urllib.parse import urlencode, urlsplit

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.db import DatabaseError
from django.shortcuts import resolve_url
from django.templatetags.static import static
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import UserProfile

from .models import (
    CatalogActivity,
    CatalogItem,
    CatalogRating,
    Category,
    Order,
    OrderItem,
)


class AnalyticsDashboardTests(TestCase):
    """Verify the administrator-facing HTML reporting interface."""

    @classmethod
    def setUpTestData(cls):
        """Create isolated accounts and catalogue reporting fixtures."""

        User = get_user_model()

        cls.administrator = User.objects.create_user(
            username="analytics_html_admin",
            email="analytics.html.admin@example.com",
            is_active=True,
        )

        cls.administrator.profile.role = UserProfile.Role.ADMIN
        cls.administrator.profile.save(update_fields=["role"])

        cls.regular_user = User.objects.create_user(
            username="analytics_html_regular",
            email="private.analytics.student@example.com",
            is_active=True,
        )

        cls.privileged_user = User.objects.create_user(
            username="analytics_html_privileged",
            is_active=True,
        )

        cls.privileged_user.profile.role = UserProfile.Role.POWER
        cls.privileged_user.profile.save(update_fields=["role"])

        cls.workspace_user = User.objects.create_user(
            username="analytics_html_workspace",
            is_active=True,
        )

        workspace_group, _ = Group.objects.get_or_create(
            name="Career Services Staff"
        )

        cls.workspace_user.groups.add(workspace_group)

        cls.inactive_administrator = User.objects.create_user(
            username="analytics_html_inactive",
            is_active=False,
        )

        cls.inactive_administrator.profile.role = (
            UserProfile.Role.ADMIN
        )

        cls.inactive_administrator.profile.save(
            update_fields=["role"]
        )

        # Django-level permissions must not bypass application roles.
        cls.django_superuser = User.objects.create_user(
            username="analytics_html_superuser",
            is_active=True,
            is_staff=True,
            is_superuser=True,
        )

        cls.django_superuser.profile.role = UserProfile.Role.REGULAR
        cls.django_superuser.profile.save(update_fields=["role"])

        # Create a parent category, child category and separate root.
        cls.workshops = Category.objects.create(
            name="Analytics Career Workshops",
            slug="analytics-career-workshops",
            is_active=True,
        )

        cls.preparation = Category.objects.create(
            name="Analytics Application Preparation",
            slug="analytics-application-preparation",
            parent=cls.workshops,
            is_active=True,
        )

        cls.advising = Category.objects.create(
            name="Analytics Career Advising",
            slug="analytics-career-advising",
            is_active=True,
        )

        cls.workshop = CatalogItem.objects.create(
            name="Analytics Interview Workshop",
            slug="analytics-interview-workshop",
            description="HTML analytics regression fixture.",
            category=cls.preparation,
            image="catalog/items/analytics-workshop.jpg",
            price=Decimal("0.00"),
            delivery_format=CatalogItem.DeliveryFormat.IN_PERSON,
            is_active=True,
            is_available=True,
        )

        cls.consultation = CatalogItem.objects.create(
            name="Analytics Career Consultation",
            slug="analytics-career-consultation",
            description="HTML analytics regression fixture.",
            category=cls.advising,
            image="catalog/items/analytics-consultation.jpg",
            price=Decimal("15.00"),
            delivery_format=CatalogItem.DeliveryFormat.IN_PERSON,
            is_active=True,
            is_available=True,
        )

        # Both ratings belong to the regular user.
        CatalogRating.objects.create(
            user=cls.regular_user,
            item=cls.workshop,
            score=4,
            review="PRIVATE_ANALYTICS_REVIEW_MARKER",
        )

        CatalogRating.objects.create(
            user=cls.regular_user,
            item=cls.consultation,
            score=5,
        )

        # Record one legitimate service-view event.
        CatalogActivity.objects.create(
            user=cls.regular_user,
            item=cls.workshop,
            activity_type=CatalogActivity.ActivityType.VIEW,
        )

    def setUp(self):
        """Authenticate the default application administrator."""

        self.dashboard_url = reverse(
            "catalog_management:analytics"
        )

        self.data_url = reverse(
            "catalog_management:analytics_data"
        )

        self.overview_url = reverse(
            "catalog_management:dashboard"
        )

        self.today = timezone.localdate()

        self.client.force_login(self.administrator)

    def assert_report_not_disclosed(self, response):
        """Ensure restricted responses do not render report data."""

        self.assertNotContains(
            response,
            'id="analytics-report"',
            status_code=response.status_code,
        )

        self.assertNotContains(
            response,
            self.workshop.name,
            status_code=response.status_code,
        )

    def assert_non_cacheable(self, response):
        """Check sensitive report responses prohibit caching."""

        directives = {
            directive.strip().lower()
            for directive in
            response.headers["Cache-Control"].split(",")
        }

        self.assertTrue(
            {"no-store", "no-cache", "private", "max-age=0"}
            .issubset(directives)
        )

        self.assertIn("Expires", response.headers)

    def test_application_administrator_can_access_dashboard(self):
        """Application administrators need no Django admin privileges."""

        self.assertFalse(self.administrator.is_staff)
        self.assertFalse(self.administrator.is_superuser)

        response = self.client.get(self.dashboard_url)

        self.assertEqual(response.status_code, 200)

        self.assertTemplateUsed(
            response,
            "catalog/management/analytics.html",
        )

        self.assertContains(response, "Career Services Analytics")
        self.assertContains(response, "Administrator report")

    def test_anonymous_visitor_is_redirected(self):
        """Anonymous visitors must authenticate before accessing data."""

        self.client.logout()

        with patch(
            "catalog.analytics_views.get_analytics_data"
        ) as service:

            response = self.client.get(self.dashboard_url)

        self.assertEqual(response.status_code, 302)

        self.assertEqual(
            urlsplit(response.url).path,
            urlsplit(resolve_url(settings.LOGIN_URL)).path,
        )

        service.assert_not_called()
        self.assert_report_not_disclosed(response)

    def test_regular_user_cannot_access_dashboard(self):
        """Regular users must not obtain administrator reports."""

        self.client.force_login(self.regular_user)

        with patch(
            "catalog.analytics_views.get_analytics_data"
        ) as service:

            response = self.client.get(self.dashboard_url)

        self.assertEqual(response.status_code, 403)

        service.assert_not_called()
        self.assert_report_not_disclosed(response)

    def test_privileged_user_cannot_access_dashboard(self):
        """Privileged Users must not obtain administrator reports."""

        self.client.force_login(self.privileged_user)

        response = self.client.get(self.dashboard_url)

        self.assertEqual(response.status_code, 403)
        self.assert_report_not_disclosed(response)

    def test_workspace_membership_does_not_grant_access(self):
        """Internal workspace access is not administration access."""

        self.client.force_login(self.workspace_user)

        response = self.client.get(self.dashboard_url)

        self.assertEqual(response.status_code, 403)
        self.assert_report_not_disclosed(response)

    def test_django_superuser_cannot_bypass_application_role(self):
        """Django privileges alone do not authorize business reports."""

        self.client.force_login(self.django_superuser)

        response = self.client.get(self.dashboard_url)

        self.assertEqual(response.status_code, 403)
        self.assert_report_not_disclosed(response)

    def test_inactive_administrator_cannot_access_dashboard(self):
        """Inactive administrators must not access reports."""

        self.client.force_login(self.inactive_administrator)

        response = self.client.get(self.dashboard_url)

        self.assertIn(response.status_code, (302, 403))
        self.assert_report_not_disclosed(response)

    def test_role_revocation_blocks_existing_session(self):
        """A previously authorized session must respect role changes."""

        initial_response = self.client.get(self.dashboard_url)

        self.assertEqual(initial_response.status_code, 200)

        UserProfile.objects.filter(
            user=self.administrator
        ).update(
            role=UserProfile.Role.REGULAR
        )

        response = self.client.get(self.dashboard_url)

        self.assertEqual(response.status_code, 403)
        self.assert_report_not_disclosed(response)

    def test_safe_http_methods_are_allowed(self):
        """The dashboard accepts GET and HEAD requests."""

        for method in ("get", "head"):

            with self.subTest(method=method):

                response = getattr(self.client, method)(
                    self.dashboard_url
                )

                self.assertEqual(response.status_code, 200)

                if method == "head":
                    self.assertEqual(response.content, b"")

    def test_unsupported_http_methods_are_rejected(self):
        """The read-only dashboard rejects unsupported methods."""

        for method in (
            "post",
            "put",
            "patch",
            "delete",
            "options",
        ):

            with self.subTest(method=method):

                response = getattr(self.client, method)(
                    self.dashboard_url
                )

                self.assertEqual(response.status_code, 405)

                allowed_methods = {
                    value.strip()
                    for value in response.headers["Allow"].split(",")
                }

                self.assertEqual(
                    allowed_methods,
                    {"GET", "HEAD"},
                )

    def test_default_reporting_period_and_form(self):
        """The default report covers the most recent 30 calendar days."""

        response = self.client.get(self.dashboard_url)

        self.assertEqual(response.status_code, 200)

        report = response.context["report"]
        form = response.context["form"]

        expected_start = self.today - timedelta(days=29)

        self.assertEqual(
            report["filters"]["start_date"],
            expected_start.isoformat(),
        )

        self.assertEqual(
            report["filters"]["end_date"],
            self.today.isoformat(),
        )

        self.assertEqual(
            report["filters"]["reporting_days"],
            30,
        )

        self.assertEqual(report["filters"]["category"], "")

        self.assertFalse(form.is_bound)

        self.assertEqual(
            form.initial["start_date"],
            expected_start,
        )

        self.assertEqual(
            form.initial["end_date"],
            self.today,
        )

        self.assertContains(response, "All categories")

    def test_server_rendered_statistics_are_accurate(self):
        """Genuine statistics must be present before JavaScript runs."""

        response = self.client.get(self.dashboard_url)

        self.assertEqual(response.status_code, 200)

        report = response.context["report"]

        self.assertEqual(report["catalogue"]["total_items"], 2)
        self.assertEqual(report["catalogue"]["available_items"], 2)
        self.assertEqual(report["catalogue"]["free_items"], 1)
        self.assertEqual(report["catalogue"]["paid_items"], 1)

        self.assertEqual(report["orders"]["active_orders"], 0)

        self.assertEqual(report["engagement"]["item_views"], 1)

        self.assertEqual(
            report["engagement"]["engaged_accounts"],
            1,
        )

        self.assertEqual(report["ratings"]["total_ratings"], 2)
        self.assertEqual(report["ratings"]["average_rating"], 4.5)
        self.assertEqual(report["ratings"]["positive_ratings"], 2)

        self.assertEqual(
            report["ratings"]["positive_percentage"],
            100.0,
        )

        self.assertContains(
            response,
            '<dd data-metric="catalogue.total_items">2</dd>',
            html=True,
        )

        self.assertContains(
            response,
            '<dd data-metric="ratings.total_ratings">2</dd>',
            html=True,
        )

        self.assertContains(
            response,
            (
                '<strong class="ba-kpi-value" '
                'data-metric="ratings.average_rating">'
                '4.5</strong>'
            ),
            html=True,
        )

    def test_parent_category_includes_child_services(self):
        """A parent filter includes services in its subcategories."""

        response = self.client.get(
            self.dashboard_url,
            {"category": self.workshops.slug},
        )

        self.assertEqual(response.status_code, 200)

        report = response.context["report"]

        self.assertEqual(
            report["filters"]["category"],
            self.workshops.slug,
        )

        self.assertEqual(report["catalogue"]["total_items"], 1)
        self.assertEqual(report["ratings"]["total_ratings"], 1)
        self.assertEqual(report["ratings"]["average_rating"], 4.0)

        self.assertContains(response, self.workshop.name)
        self.assertNotContains(response, self.consultation.name)

    def test_single_day_filter_and_grammar(self):
        """A one-day report retains correct dates and singular wording."""

        response = self.client.get(
            self.dashboard_url,
            {
                "start_date": self.today.isoformat(),
                "end_date": self.today.isoformat(),
            },
        )

        self.assertEqual(response.status_code, 200)

        report = response.context["report"]

        self.assertEqual(report["filters"]["reporting_days"], 1)

        self.assertEqual(
            len(report["orders"]["daily_orders"]),
            1,
        )

        self.assertEqual(
            len(report["engagement"]["daily_engagement"]),
            1,
        )

        self.assertContains(
            response,
            '<span id="analytics-reporting-days">'
            '1 calendar day</span>',
            html=True,
        )

    def test_html_report_matches_json_endpoint(self):
        """Both interfaces must return the same reporting statistics."""

        filters = {
            "start_date": self.today.isoformat(),
            "end_date": self.today.isoformat(),
            "category": self.workshops.slug,
        }

        html_response = self.client.get(
            self.dashboard_url,
            filters,
        )

        json_response = self.client.get(
            self.data_url,
            filters,
        )

        self.assertEqual(html_response.status_code, 200)
        self.assertEqual(json_response.status_code, 200)

        self.assertEqual(
            html_response.context["report"],
            json_response.json(),
        )

    def test_invalid_reporting_dates_are_rejected(self):
        """Invalid date ranges must not generate a report."""

        yesterday = self.today - timedelta(days=1)
        tomorrow = self.today + timedelta(days=1)

        invalid_filters = [
            {
                "start_date": self.today.isoformat(),
                "end_date": yesterday.isoformat(),
            },
            {
                "start_date": self.today.isoformat(),
                "end_date": tomorrow.isoformat(),
            },
            {
                "start_date": "not-a-date",
                "end_date": self.today.isoformat(),
            },
            {
                "start_date": self.today.isoformat(),
            },
            {
                "start_date": (
                    self.today - timedelta(days=366)
                ).isoformat(),
                "end_date": self.today.isoformat(),
            },
        ]

        for filters in invalid_filters:

            with self.subTest(filters=filters):

                with patch(
                    "catalog.analytics_views.get_analytics_data"
                ) as service:

                    response = self.client.get(
                        self.dashboard_url,
                        filters,
                    )

                self.assertEqual(response.status_code, 400)
                self.assertIsNone(response.context["report"])

                service.assert_not_called()

                self.assertContains(
                    response,
                    "Unable to generate report",
                    status_code=400,
                )

                self.assert_report_not_disclosed(response)

    def test_duplicate_filter_parameters_are_rejected(self):
        """Repeated query parameters must not create ambiguous filters."""

        query = urlencode([
            ("category", self.workshops.slug),
            ("category", self.advising.slug),
        ])

        response = self.client.get(
            f"{self.dashboard_url}?{query}"
        )

        self.assertEqual(response.status_code, 400)
        self.assertIsNone(response.context["report"])
        self.assert_report_not_disclosed(response)

    def test_invalid_category_is_not_reflected(self):
        """Invalid category input must produce a controlled error."""

        invalid_category = "PRIVATE_INVALID_CATEGORY_MARKER"

        response = self.client.get(
            self.dashboard_url,
            {"category": invalid_category},
        )

        self.assertEqual(response.status_code, 400)
        self.assertIsNone(response.context["report"])

        self.assertContains(
            response,
            "Select a valid catalogue category.",
            status_code=400,
        )

        self.assertNotContains(
            response,
            invalid_category,
            status_code=400,
        )

    def test_service_validation_error_is_handled(self):
        """A category removed during processing must fail safely."""

        with patch(
            "catalog.analytics_views.get_analytics_data",
            side_effect=ValidationError(
                "PRIVATE_VALIDATION_DETAILS"
            ),
        ):

            response = self.client.get(self.dashboard_url)

        self.assertEqual(response.status_code, 400)
        self.assertIsNone(response.context["report"])

        self.assertContains(
            response,
            "The reporting filters are no longer valid.",
            status_code=400,
        )

        self.assertNotContains(
            response,
            "PRIVATE_VALIDATION_DETAILS",
            status_code=400,
        )

    def test_database_failure_returns_controlled_response(self):
        """Database exceptions must not expose technical details."""

        with patch(
            "catalog.analytics_views.get_analytics_data",
            side_effect=DatabaseError(
                "PRIVATE_DATABASE_ERROR_DETAILS"
            ),
        ):

            with self.assertLogs(
                "catalog.analytics_views",
                level="ERROR",
            ):

                response = self.client.get(self.dashboard_url)

        self.assertEqual(response.status_code, 503)
        self.assertIsNone(response.context["report"])

        self.assertContains(
            response,
            "Analytics are temporarily unavailable.",
            status_code=503,
        )

        self.assertNotContains(
            response,
            "PRIVATE_DATABASE_ERROR_DETAILS",
            status_code=503,
        )

        self.assert_report_not_disclosed(response)
        self.assert_non_cacheable(response)

    def test_successful_and_invalid_reports_are_not_cached(self):
        """Sensitive report responses must prohibit caching."""

        valid_response = self.client.get(self.dashboard_url)

        invalid_response = self.client.get(
            self.dashboard_url,
            {"category": "unknown-category"},
        )

        self.assertEqual(valid_response.status_code, 200)
        self.assertEqual(invalid_response.status_code, 400)

        self.assert_non_cacheable(valid_response)
        self.assert_non_cacheable(invalid_response)

    def test_individual_account_details_are_not_disclosed(self):
        """Aggregate reports must not reveal student identities."""

        response = self.client.get(self.dashboard_url)

        self.assertEqual(response.status_code, 200)

        private_values = [
            self.regular_user.username,
            self.regular_user.email,
            "PRIVATE_ANALYTICS_REVIEW_MARKER",
        ]

        for value in private_values:

            with self.subTest(value=value):

                self.assertNotContains(response, value)

    def test_navigation_and_external_assets(self):
        """Navigation and progressive enhancement use valid URLs."""

        response = self.client.get(self.dashboard_url)

        self.assertEqual(response.status_code, 200)

        self.assertContains(
            response,
            f'href="{self.overview_url}"',
        )

        self.assertContains(
            response,
            f'action="{self.dashboard_url}"',
        )

        self.assertContains(
            response,
            f'data-analytics-endpoint="{self.data_url}"',
        )

        css_url = static("css/catalog-analytics.css")
        js_url = static("js/catalog-analytics.js")

        self.assertContains(response, f'href="{css_url}"')
        self.assertContains(response, f'src="{js_url}"')

        overview_response = self.client.get(
            self.overview_url
        )

        self.assertEqual(overview_response.status_code, 200)

        self.assertContains(
            overview_response,
            f'href="{self.dashboard_url}"',
        )

        self.assertContains(
            overview_response,
            "View Business Analytics",
        )

    def test_server_rendered_tables_are_available_without_javascript(self):
        """All ten charts and two opportunity reports have data tables."""

        response = self.client.get(self.dashboard_url)

        self.assertEqual(response.status_code, 200)

        table_ids = [
            "category-distribution-rows",
            "daily-orders-rows",
            "daily-revenue-rows",
            "best-selling-items-rows",
            "daily-engagement-rows",
            "popular-services-rows",
            "rating-distribution-rows",
            "highest-rated-items-rows",
            "most-viewed-categories-rows",
            "no-view-items-rows",
            "no-sale-items-rows",
            "daily-registrations-rows",
        ]

        for table_id in table_ids:

            with self.subTest(table=table_id):

                self.assertContains(
                    response,
                    f'<tbody id="{table_id}">',
                )

        self.assertContains(
            response,
            (
                '<tr>'
                '<th scope="row">4/5</th>'
                '<td>1</td>'
                '</tr>'
            ),
            html=True,
        )

        self.assertContains(
            response,
            (
                '<tr>'
                '<th scope="row">5/5</th>'
                '<td>1</td>'
                '</tr>'
            ),
            html=True,
        )

        self.assertContains(response, 'method="get"')
        self.assertContains(response, 'type="submit"')

    def test_local_chartjs_loads_before_analytics_script(self):
        """
        Load the pinned local charting library before
        the dependent dashboard enhancement script.
        """

        response = self.client.get(self.dashboard_url)

        self.assertEqual(response.status_code, 200)

        chart_url = static(
            "vendor/chartjs/4.6.2/chart.umd.min.js"
        )

        analytics_url = static(
            "js/catalog-analytics.js"
        )

        self.assertContains(
            response,
            f'<script src="{chart_url}" defer></script>',
            count=1,
            html=True,
        )

        self.assertContains(
            response,
            f'<script src="{analytics_url}" defer></script>',
            count=1,
            html=True,
        )

        content = response.content.decode(
            response.charset
        )

        self.assertLess(
            content.index(f'src="{chart_url}"'),
            content.index(f'src="{analytics_url}"'),
        )

    def test_empty_order_analytics_are_server_rendered(self):
        """
        Reports without orders must display meaningful
        empty states and zero monetary values.
        """

        response = self.client.get(
            self.dashboard_url,
            {
                "start_date": self.today.isoformat(),
                "end_date": self.today.isoformat(),
            },
        )

        self.assertEqual(response.status_code, 200)

        self.assertContains(
            response,
            'id="daily-revenue-chart"',
            count=1,
        )

        self.assertContains(
            response,
            'id="best-selling-items-chart"',
            count=1,
        )

        self.assertContains(
            response,
            (
                '<tbody id="daily-revenue-rows">'
                '<tr>'
                f'<th scope="row">{self.today.isoformat()}</th>'
                '<td>€0.00</td>'
                '</tr>'
                '</tbody>'
            ),
            html=True,
        )

        self.assertContains(
            response,
            (
                '<tbody id="best-selling-items-rows">'
                '<tr>'
                '<td colspan="2">No qualifying orders.</td>'
                '</tr>'
                '</tbody>'
            ),
            html=True,
        )

    def test_order_analytics_render_historical_prices_and_rankings(self):
        """
        Render genuine monetary totals and service rankings
        using historical order prices and ordered quantities.
        """

        order = Order.objects.create(
            user=self.regular_user,
            status=Order.OrderStatus.CONFIRMED,
            total_amount=Decimal("25.00"),
        )

        # The historical price intentionally differs
        # from the current catalogue price of €15.00.
        OrderItem.objects.create(
            order=order,
            catalog_item=self.consultation,
            item_name=self.consultation.name,
            quantity=2,
            unit_price=Decimal("12.50"),
        )

        OrderItem.objects.create(
            order=order,
            catalog_item=self.workshop,
            item_name=self.workshop.name,
            quantity=3,
            unit_price=Decimal("0.00"),
        )

        response = self.client.get(
            self.dashboard_url,
            {
                "start_date": self.today.isoformat(),
                "end_date": self.today.isoformat(),
            },
        )

        self.assertEqual(response.status_code, 200)

        self.assertContains(
            response,
            (
                '<tbody id="daily-revenue-rows">'
                '<tr>'
                f'<th scope="row">{self.today.isoformat()}</th>'
                '<td>€25.00</td>'
                '</tr>'
                '</tbody>'
            ),
            html=True,
        )

        self.assertContains(
            response,
            (
                '<tbody id="best-selling-items-rows">'
                '<tr>'
                f'<th scope="row">{self.workshop.name}</th>'
                '<td>3</td>'
                '</tr>'
                '<tr>'
                f'<th scope="row">{self.consultation.name}</th>'
                '<td>2</td>'
                '</tr>'
                '</tbody>'
            ),
            html=True,
        )

        # A category filter must restrict both monetary
        # totals and rankings to matching order lines.
        filtered_response = self.client.get(
            self.dashboard_url,
            {
                "start_date": self.today.isoformat(),
                "end_date": self.today.isoformat(),
                "category": self.advising.slug,
            },
        )

        self.assertEqual(
            filtered_response.status_code,
            200,
        )

        self.assertContains(
            filtered_response,
            (
                '<tbody id="best-selling-items-rows">'
                '<tr>'
                f'<th scope="row">{self.consultation.name}</th>'
                '<td>2</td>'
                '</tr>'
                '</tbody>'
            ),
            html=True,
        )

        self.assertNotContains(
            filtered_response,
            self.workshop.name,
        )

        self.assertEqual(
            filtered_response.context["report"]["orders"][
                "simulated_order_value"
            ],
            "25.00",
        )

    def test_cancelled_orders_do_not_contribute_to_order_panels(self):
        """
        Cancelled orders must not produce simulated
        revenue or best-selling service rankings.
        """

        order = Order.objects.create(
            user=self.regular_user,
            status=Order.OrderStatus.CANCELLED,
            total_amount=Decimal("45.00"),
        )

        OrderItem.objects.create(
            order=order,
            catalog_item=self.consultation,
            item_name=self.consultation.name,
            quantity=3,
            unit_price=Decimal("15.00"),
        )

        response = self.client.get(
            self.dashboard_url,
            {
                "start_date": self.today.isoformat(),
                "end_date": self.today.isoformat(),
            },
        )

        self.assertEqual(response.status_code, 200)

        orders = response.context["report"]["orders"]

        self.assertEqual(orders["total_orders"], 1)
        self.assertEqual(orders["cancelled_orders"], 1)
        self.assertEqual(orders["active_orders"], 0)

        self.assertEqual(
            orders["simulated_order_value"],
            "0.00",
        )

        self.assertEqual(
            orders["best_selling_items"],
            [],
        )

        self.assertContains(
            response,
            (
                '<tbody id="daily-revenue-rows">'
                '<tr>'
                f'<th scope="row">{self.today.isoformat()}</th>'
                '<td>€0.00</td>'
                '</tr>'
                '</tbody>'
            ),
            html=True,
        )

        self.assertContains(
            response,
            "No qualifying orders.",
        )

    def test_empty_catalogue_renders_successfully(self):
        """An empty reporting dataset must remain usable."""

        CatalogRating.objects.all().delete()
        CatalogActivity.objects.all().delete()
        CatalogItem.objects.all().delete()

        response = self.client.get(self.dashboard_url)

        self.assertEqual(response.status_code, 200)

        report = response.context["report"]

        self.assertEqual(report["catalogue"]["total_items"], 0)

        self.assertEqual(
            report["catalogue"]["available_items"],
            0,
        )

        self.assertEqual(report["ratings"]["total_ratings"], 0)
        self.assertIsNone(report["ratings"]["average_rating"])

        self.assertIsNone(
            report["ratings"]["positive_percentage"]
        )

        self.assertContains(
            response,
            "No catalogue services found.",
        )

        self.assertContains(
            response,
            "No recorded service views.",
        )

    def test_analytics_requests_do_not_create_activity(self):
        """Viewing administration reports must not alter catalogue data."""

        original_counts = (
            CatalogItem.objects.count(),
            CatalogRating.objects.count(),
            CatalogActivity.objects.count(),
        )

        response = self.client.get(self.dashboard_url)

        self.assertEqual(response.status_code, 200)

        final_counts = (
            CatalogItem.objects.count(),
            CatalogRating.objects.count(),
            CatalogActivity.objects.count(),
        )

        self.assertEqual(original_counts, final_counts)

    def test_selected_category_has_readable_label(self):
        """Server-rendered reports must display readable category labels."""

        response = self.client.get(
            self.dashboard_url,
            {"category": self.preparation.slug},
        )

        self.assertEqual(response.status_code, 200)

        form = response.context["form"]

        expected_label = dict(
            form.fields["category"].choices
        )[self.preparation.slug]

        self.assertEqual(
            response.context["category_label"],
            expected_label,
        )

        self.assertNotEqual(
            expected_label,
            self.preparation.slug,
        )

        self.assertContains(
            response,
            (
                '<strong id="analytics-category">'
                f'{expected_label}'
                '</strong>'
            ),
            html=True,
        )

    def test_invalid_filters_have_accessible_error_associations(self):
        """Reporting controls must reference existing error messages."""

        response = self.client.get(
            self.dashboard_url,
            {
                "start_date": self.today.isoformat(),
                "end_date": (
                    self.today - timedelta(days=1)
                ).isoformat(),
            },
        )

        self.assertEqual(response.status_code, 400)

        self.assertContains(
            response,
            'id="analytics-filter-errors"',
            count=1,
            status_code=400,
        )

        self.assertContains(
            response,
            'aria-describedby="analytics-filter-errors"',
            count=3,
            status_code=400,
        )

        self.assertIsNone(response.context["report"])

    def test_highest_rated_services_render_rankings_and_filters(self):
        """
        Render highest-rated services in ranking order,
        including formatted averages and rating counts.
        """

        response = self.client.get(self.dashboard_url)

        self.assertEqual(response.status_code, 200)

        self.assertContains(
            response,
            'id="highest-rated-items-chart"',
            count=1,
        )

        self.assertContains(
            response,
            (
                '<tbody id="highest-rated-items-rows">'
                '<tr>'
                f'<th scope="row">{self.consultation.name}</th>'
                '<td>5.00/5</td>'
                '<td>1</td>'
                '</tr>'
                '<tr>'
                f'<th scope="row">{self.workshop.name}</th>'
                '<td>4.00/5</td>'
                '<td>1</td>'
                '</tr>'
                '</tbody>'
            ),
            html=True,
        )

        filtered_response = self.client.get(
            self.dashboard_url,
            {"category": self.workshops.slug},
        )

        self.assertEqual(
            filtered_response.status_code,
            200,
        )

        self.assertContains(
            filtered_response,
            (
                '<tbody id="highest-rated-items-rows">'
                '<tr>'
                f'<th scope="row">{self.workshop.name}</th>'
                '<td>4.00/5</td>'
                '<td>1</td>'
                '</tr>'
                '</tbody>'
            ),
            html=True,
        )

        self.assertNotContains(
            filtered_response,
            self.consultation.name,
        )

    def test_empty_highest_rated_services_are_server_rendered(self):
        """Reports without ratings must provide an explicit empty state."""

        CatalogRating.objects.all().delete()

        response = self.client.get(self.dashboard_url)

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            response.context["report"]["ratings"][
                "highest_rated_items"
            ],
            [],
        )

        self.assertContains(
            response,
            (
                '<tbody id="highest-rated-items-rows">'
                '<tr>'
                '<td colspan="3">'
                'No rated services during this period.'
                '</td>'
                '</tr>'
                '</tbody>'
            ),
            html=True,
        )

    def test_most_viewed_categories_render_rankings_and_filters(self):
        """
        Rank categories by recorded views and attribute
        each view to the directly assigned service category.
        """

        for user in (
            self.regular_user,
            self.privileged_user,
        ):
            CatalogActivity.objects.create(
                user=user,
                item=self.consultation,
                activity_type=CatalogActivity.ActivityType.VIEW,
            )

        response = self.client.get(self.dashboard_url)

        self.assertEqual(response.status_code, 200)

        self.assertContains(
            response,
            'id="most-viewed-categories-chart"',
            count=1,
        )

        rows = response.context["report"]["engagement"][
            "most_viewed_categories"
        ]

        self.assertEqual(len(rows), 2)

        self.assertIn(
            self.advising.name,
            rows[0]["label"],
        )

        self.assertIn(
            self.preparation.name,
            rows[1]["label"],
        )

        self.assertEqual(rows[0]["count"], 2)
        self.assertEqual(rows[1]["count"], 1)

        self.assertContains(
            response,
            (
                '<tbody id="most-viewed-categories-rows">'
                '<tr>'
                f'<th scope="row">{rows[0]["label"]}</th>'
                '<td>2</td>'
                '</tr>'
                '<tr>'
                f'<th scope="row">{rows[1]["label"]}</th>'
                '<td>1</td>'
                '</tr>'
                '</tbody>'
            ),
            html=True,
        )

        filtered_response = self.client.get(
            self.dashboard_url,
            {"category": self.workshops.slug},
        )

        self.assertEqual(
            filtered_response.status_code,
            200,
        )

        filtered_rows = filtered_response.context[
            "report"
        ]["engagement"]["most_viewed_categories"]

        self.assertEqual(len(filtered_rows), 1)

        self.assertIn(
            self.preparation.name,
            filtered_rows[0]["label"],
        )

        self.assertEqual(filtered_rows[0]["count"], 1)

        self.assertContains(
            filtered_response,
            (
                '<tbody id="most-viewed-categories-rows">'
                '<tr>'
                f'<th scope="row">{filtered_rows[0]["label"]}</th>'
                '<td>1</td>'
                '</tr>'
                '</tbody>'
            ),
            html=True,
        )

    def test_empty_most_viewed_categories_are_server_rendered(self):
        """Reports without category views must render an empty state."""

        CatalogActivity.objects.all().delete()

        response = self.client.get(self.dashboard_url)

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            response.context["report"]["engagement"][
                "most_viewed_categories"
            ],
            [],
        )

        self.assertContains(
            response,
            (
                '<tbody id="most-viewed-categories-rows">'
                '<tr>'
                '<td colspan="2">'
                'No recorded category views.'
                '</td>'
                '</tr>'
                '</tbody>'
            ),
            html=True,
        )

    def test_services_without_views_render_counts_and_filters(self):
        """Render services without views and respect category scope."""

        response = self.client.get(self.dashboard_url)

        self.assertEqual(response.status_code, 200)

        self.assertContains(
            response,
            '<dd data-metric="underperforming.no_view_count">1</dd>',
            html=True,
        )

        self.assertContains(
            response,
            (
                '<tbody id="no-view-items-rows">'
                '<tr>'
                f'<th scope="row">{self.consultation.name}</th>'
                '</tr>'
                '</tbody>'
            ),
            html=True,
        )

        filtered_response = self.client.get(
            self.dashboard_url,
            {"category": self.advising.slug},
        )

        self.assertEqual(filtered_response.status_code, 200)

        self.assertContains(
            filtered_response,
            (
                '<tbody id="no-view-items-rows">'
                '<tr>'
                f'<th scope="row">{self.consultation.name}</th>'
                '</tr>'
                '</tbody>'
            ),
            html=True,
        )

        parent_response = self.client.get(
            self.dashboard_url,
            {"category": self.workshops.slug},
        )

        self.assertEqual(parent_response.status_code, 200)

        self.assertContains(
            parent_response,
            '<dd data-metric="underperforming.no_view_count">0</dd>',
            html=True,
        )

        self.assertContains(
            parent_response,
            (
                '<tbody id="no-view-items-rows">'
                '<tr>'
                '<td colspan="1">'
                'No services without views were identified.'
                '</td>'
                '</tr>'
                '</tbody>'
            ),
            html=True,
        )

    def test_services_without_sales_render_counts_and_filters(self):
        """Render unsold services and exclude qualifying order items."""

        response = self.client.get(self.dashboard_url)

        self.assertEqual(response.status_code, 200)

        self.assertContains(
            response,
            '<dd data-metric="underperforming.no_sale_count">2</dd>',
            html=True,
        )

        self.assertContains(
            response,
            (
                '<tbody id="no-sale-items-rows">'
                '<tr>'
                f'<th scope="row">{self.consultation.name}</th>'
                '</tr>'
                '<tr>'
                f'<th scope="row">{self.workshop.name}</th>'
                '</tr>'
                '</tbody>'
            ),
            html=True,
        )

        order = Order.objects.create(
            user=self.regular_user,
            status=Order.OrderStatus.CONFIRMED,
            total_amount=Decimal("15.00"),
        )

        OrderItem.objects.create(
            order=order,
            catalog_item=self.consultation,
            item_name=self.consultation.name,
            quantity=1,
            unit_price=Decimal("15.00"),
        )

        updated_response = self.client.get(self.dashboard_url)

        self.assertEqual(updated_response.status_code, 200)

        self.assertContains(
            updated_response,
            '<dd data-metric="underperforming.no_sale_count">1</dd>',
            html=True,
        )

        self.assertContains(
            updated_response,
            (
                '<tbody id="no-sale-items-rows">'
                '<tr>'
                f'<th scope="row">{self.workshop.name}</th>'
                '</tr>'
                '</tbody>'
            ),
            html=True,
        )

        filtered_response = self.client.get(
            self.dashboard_url,
            {"category": self.workshops.slug},
        )

        self.assertEqual(filtered_response.status_code, 200)

        self.assertContains(
            filtered_response,
            (
                '<tbody id="no-sale-items-rows">'
                '<tr>'
                f'<th scope="row">{self.workshop.name}</th>'
                '</tr>'
                '</tbody>'
            ),
            html=True,
        )

    def test_empty_services_without_views_are_server_rendered(self):
        """Render a zero count when all eligible services have views."""

        CatalogActivity.objects.create(
            user=self.regular_user,
            item=self.consultation,
            activity_type=CatalogActivity.ActivityType.VIEW,
        )

        response = self.client.get(self.dashboard_url)

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            response.context["report"]["underperforming"][
                "no_view_items"
            ],
            [],
        )

        self.assertContains(
            response,
            '<dd data-metric="underperforming.no_view_count">0</dd>',
            html=True,
        )

        self.assertContains(
            response,
            (
                '<tbody id="no-view-items-rows">'
                '<tr>'
                '<td colspan="1">'
                'No services without views were identified.'
                '</td>'
                '</tr>'
                '</tbody>'
            ),
            html=True,
        )

    def test_empty_services_without_sales_are_server_rendered(self):
        """Render a zero count when all eligible services have sales."""

        order = Order.objects.create(
            user=self.regular_user,
            status=Order.OrderStatus.CONFIRMED,
            total_amount=Decimal("15.00"),
        )

        for item, price in (
            (self.consultation, Decimal("15.00")),
            (self.workshop, Decimal("0.00")),
        ):
            OrderItem.objects.create(
                order=order,
                catalog_item=item,
                item_name=item.name,
                quantity=1,
                unit_price=price,
            )

        response = self.client.get(self.dashboard_url)

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            response.context["report"]["underperforming"][
                "no_sale_items"
            ],
            [],
        )

        self.assertContains(
            response,
            '<dd data-metric="underperforming.no_sale_count">0</dd>',
            html=True,
        )

        self.assertContains(
            response,
            (
                '<tbody id="no-sale-items-rows">'
                '<tr>'
                '<td colspan="1">'
                'No services without sales were identified.'
                '</td>'
                '</tr>'
                '</tbody>'
            ),
            html=True,
        )

    def prepare_registration_fixtures(self):
        """
        Establish deterministic registration dates for
        isolated dashboard regression tests.
        """

        User = get_user_model()

        start_date = self.today - timedelta(days=3)
        middle_date = start_date + timedelta(days=1)
        end_date = start_date + timedelta(days=2)

        def timestamp(day):
            return timezone.make_aware(
                datetime.combine(day, time(12, 0))
            )

        # Exclude unrelated accounts from this reporting period.
        User.objects.all().update(
            date_joined=timestamp(
                start_date - timedelta(days=1)
            ),
        )

        User.objects.filter(
            pk__in=[
                self.administrator.pk,
                self.regular_user.pk,
                self.inactive_administrator.pk,
            ]
        ).update(
            date_joined=timestamp(start_date),
        )

        User.objects.filter(
            pk__in=[
                self.privileged_user.pk,
                self.workspace_user.pk,
                self.django_superuser.pk,
            ]
        ).update(
            date_joined=timestamp(end_date),
        )

        return start_date, middle_date, end_date

    def assert_registration_table(self, response, daily_rows):
        """Verify the complete server-rendered registration table."""

        expected_rows = "".join(
            (
                "<tr>"
                f'<th scope="row">{day.isoformat()}</th>'
                f"<td>{count}</td>"
                "</tr>"
            )
            for day, count in daily_rows
        )

        self.assertContains(
            response,
            (
                '<tbody id="daily-registrations-rows">'
                + expected_rows
                + "</tbody>"
            ),
            html=True,
        )

    def test_registration_statistics_render_totals_and_daily_counts(self):
        """
        Render aggregate registration statistics for
        existing accounts of all roles, including inactive accounts.
        """

        start, middle, end = self.prepare_registration_fixtures()

        response = self.client.get(
            self.dashboard_url,
            {
                "start_date": start.isoformat(),
                "end_date": end.isoformat(),
            },
        )

        self.assertEqual(response.status_code, 200)

        registrations = response.context["report"]["registrations"]

        self.assertEqual(
            registrations["total_registrations"],
            6,
        )

        self.assertEqual(
            registrations["daily_registrations"],
            [
                {"date": start.isoformat(), "count": 3},
                {"date": middle.isoformat(), "count": 0},
                {"date": end.isoformat(), "count": 3},
            ],
        )

        self.assertContains(
            response,
            'id="daily-registrations-chart"',
            count=1,
        )

        self.assertContains(
            response,
            '<dd data-metric="registrations.total_registrations">6</dd>',
            html=True,
        )

        self.assert_registration_table(
            response,
            [(start, 3), (middle, 0), (end, 3)],
        )

        self.assertContains(
            response,
            "View daily registration data",
        )

        self.assertNotContains(
            response,
            self.regular_user.email,
        )

    def test_registration_statistics_are_category_independent(self):
        """
        Catalogue filters must not alter registration
        totals or their server-rendered daily data.
        """

        start, middle, end = self.prepare_registration_fixtures()

        filters = {
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
        }

        baseline = self.client.get(
            self.dashboard_url,
            filters,
        )

        self.assertEqual(baseline.status_code, 200)

        expected = baseline.context["report"]["registrations"]

        for category in (
            self.workshops,
            self.preparation,
            self.advising,
        ):

            with self.subTest(category=category.slug):

                response = self.client.get(
                    self.dashboard_url,
                    {
                        **filters,
                        "category": category.slug,
                    },
                )

                self.assertEqual(response.status_code, 200)

                self.assertEqual(
                    response.context["report"]["registrations"],
                    expected,
                )

                self.assertContains(
                    response,
                    '<dd data-metric="registrations.total_registrations">6</dd>',
                    html=True,
                )

                self.assert_registration_table(
                    response,
                    [(start, 3), (middle, 0), (end, 3)],
                )

    def test_empty_registration_period_is_server_rendered(self):
        """Periods without registrations retain genuine zero values."""

        start, _, _ = self.prepare_registration_fixtures()

        empty_start = start - timedelta(days=3)
        empty_end = start - timedelta(days=2)

        response = self.client.get(
            self.dashboard_url,
            {
                "start_date": empty_start.isoformat(),
                "end_date": empty_end.isoformat(),
            },
        )

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            response.context["report"]["registrations"][
                "total_registrations"
            ],
            0,
        )

        self.assertContains(
            response,
            '<dd data-metric="registrations.total_registrations">0</dd>',
            html=True,
        )

        self.assert_registration_table(
            response,
            [(empty_start, 0), (empty_end, 0)],
        )

    def test_single_day_registration_statistics_are_server_rendered(self):
        """A single-day report must include exactly one daily record."""

        start, _, _ = self.prepare_registration_fixtures()

        response = self.client.get(
            self.dashboard_url,
            {
                "start_date": start.isoformat(),
                "end_date": start.isoformat(),
            },
        )

        self.assertEqual(response.status_code, 200)

        registrations = response.context["report"]["registrations"]

        self.assertEqual(
            registrations["total_registrations"],
            3,
        )

        self.assertEqual(
            registrations["daily_registrations"],
            [
                {"date": start.isoformat(), "count": 3},
            ],
        )

        self.assertContains(
            response,
            '<dd data-metric="registrations.total_registrations">3</dd>',
            html=True,
        )

        self.assert_registration_table(
            response,
            [(start, 3)],
        )
