
"""
Automated tests for TaskFlow's centralized administration dashboard.

Verify administrator authorization, supported HTTP methods,
database-driven statistics, management navigation and empty
catalogue behaviour using isolated test database records.
"""

from datetime import timedelta
from decimal import Decimal
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.shortcuts import resolve_url
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import StudentRegistrationRequest, UserProfile

from .models import Category, CatalogItem


class AdministrationDashboardTests(TestCase):
    """
    Verify the centralized administration dashboard and
    its integration with existing management modules.
    """

    @classmethod
    def setUpTestData(cls):
        """
        Create reusable account, registration and catalogue
        fixtures in the isolated test database.
        """

        User = get_user_model()

        # Application administrator without Django admin privileges.
        cls.administrator = User.objects.create_user(
            username="dashboard_admin",
            email="dashboard.admin@example.com",
            is_active=True,
        )

        cls.administrator.profile.role = UserProfile.Role.ADMIN
        cls.administrator.profile.save(update_fields=["role"])

        # Active Regular User.
        cls.regular_user = User.objects.create_user(
            username="dashboard_regular",
            email="dashboard.regular@example.com",
            is_active=True,
        )

        # Active Privileged User.
        cls.privileged_user = User.objects.create_user(
            username="dashboard_privileged",
            email="dashboard.privileged@example.com",
            is_active=True,
        )

        cls.privileged_user.profile.role = UserProfile.Role.POWER
        cls.privileged_user.profile.save(update_fields=["role"])

        # Inactive account retaining the Administrator role.
        cls.inactive_administrator = User.objects.create_user(
            username="dashboard_inactive",
            email="dashboard.inactive@example.com",
            is_active=False,
        )

        cls.inactive_administrator.profile.role = (
            UserProfile.Role.ADMIN
        )

        cls.inactive_administrator.profile.save(
            update_fields=["role"]
        )

        # Create registration requests representing each status.
        cls.registration_statuses = [
            StudentRegistrationRequest.Status.PENDING,
            StudentRegistrationRequest.Status.PENDING,
            StudentRegistrationRequest.Status.APPROVED,
            StudentRegistrationRequest.Status.REJECTED,
        ]

        cls.pending_password_hash = make_password(
            "DashboardFixturePassword!123"
        )

        for index, status in enumerate(
            cls.registration_statuses
        ):

            is_pending = (
                status == StudentRegistrationRequest.Status.PENDING
            )

            StudentRegistrationRequest.objects.create(
                username=f"dashboard_applicant_{index}",
                first_name="Dashboard",
                last_name=f"Applicant {index}",
                email=f"applicant{index}@example.com",
                password_hash=(
                    cls.pending_password_hash
                    if is_pending
                    else ""
                ),
                status=status,
                reviewed_by=(
                    None
                    if is_pending
                    else cls.administrator
                ),
                reviewed_at=(
                    None
                    if is_pending
                    else timezone.now()
                ),
            )

        # Include a category, subcategory and inactive category.
        cls.category = Category.objects.create(
            name="Dashboard Career Workshops",
            slug="dashboard-career-workshops",
            description="Career development workshops.",
            is_active=True,
        )

        cls.subcategory = Category.objects.create(
            name="Dashboard Interview Skills",
            slug="dashboard-interview-skills",
            description="Interview preparation workshops.",
            parent=cls.category,
            is_active=True,
        )

        cls.inactive_category = Category.objects.create(
            name="Dashboard Archived Resources",
            slug="dashboard-archived-resources",
            description="An inactive catalogue category.",
            is_active=False,
        )

        # Cover every combination of active and available flags.
        #
        # Five items have both flags enabled.
        # Three items must be excluded from availability.
        availability_states = [
            (False, True),
            (True, False),
            (False, False),
            (True, True),
            (True, True),
            (True, True),
            (True, True),
            (True, True),
        ]

        cls.items = []

        base_time = timezone.now() - timedelta(days=10)

        for index, (is_active, is_available) in enumerate(
            availability_states
        ):

            item = CatalogItem.objects.create(
                name=f"Dashboard Workshop {index}",
                slug=f"dashboard-workshop-{index}",
                description="Catalogue dashboard test fixture.",
                category=(
                    cls.inactive_category
                    if index == 7
                    else cls.subcategory
                ),
                image=f"catalog/items/dashboard-test-{index}.jpg",
                price=Decimal("10.00"),
                delivery_format=(
                    CatalogItem.DeliveryFormat.IN_PERSON
                ),
                is_active=is_active,
                is_available=is_available,
            )

            # Give the final two entries the same timestamp
            # to verify deterministic primary-key ordering.
            created_at = base_time + timedelta(
                days=min(index, 6)
            )

            CatalogItem.objects.filter(pk=item.pk).update(
                created_at=created_at
            )

            item.refresh_from_db()

            cls.items.append(item)

    def setUp(self):
        """
        Authenticate the default administrator before each test.
        Individual authorization tests replace this session.
        """

        self.dashboard_url = reverse(
            "catalog_management:dashboard"
        )

        self.client.force_login(self.administrator)

    def test_application_administrator_can_access_dashboard(self):
        """
        Application-level Administrator access must not
        depend on Django staff or superuser privileges.
        """

        self.assertFalse(self.administrator.is_staff)
        self.assertFalse(self.administrator.is_superuser)

        response = self.client.get(self.dashboard_url)

        self.assertEqual(response.status_code, 200)

        self.assertTemplateUsed(
            response,
            "catalog/management/dashboard.html",
        )

        self.assertContains(response, "Administration Overview")
        self.assertContains(response, "Account Overview")
        self.assertContains(response, "Management Modules")
        self.assertContains(response, "Catalogue Overview")
        self.assertContains(response, "Recent Catalogue Items")

    def test_regular_user_cannot_access_dashboard(self):
        """Regular Users must receive HTTP 403."""

        self.client.force_login(self.regular_user)

        response = self.client.get(self.dashboard_url)

        self.assertEqual(response.status_code, 403)

    def test_privileged_user_cannot_access_dashboard(self):
        """Privileged Users must receive HTTP 403."""

        self.client.force_login(self.privileged_user)

        response = self.client.get(self.dashboard_url)

        self.assertEqual(response.status_code, 403)

    def test_anonymous_user_is_redirected_to_login(self):
        """Unauthenticated users must authenticate first."""

        self.client.logout()

        response = self.client.get(self.dashboard_url)

        self.assertEqual(response.status_code, 302)

        self.assertEqual(
            urlsplit(response.url).path,
            urlsplit(resolve_url(settings.LOGIN_URL)).path,
        )

    def test_inactive_administrator_cannot_access_dashboard(self):
        """
        An inactive account must not gain access even when
        its application role remains Administrator.
        """

        self.client.force_login(
            self.inactive_administrator
        )

        response = self.client.get(self.dashboard_url)

        # Django's authentication backend may treat an
        # inactive account as unauthenticated.
        self.assertIn(response.status_code, (302, 403))

        self.assertNotContains(
            response,
            "Administration Overview",
            status_code=response.status_code,
        )

    def test_safe_http_methods_are_allowed(self):
        """Administrators may retrieve the dashboard."""

        for method in ("get", "head"):

            with self.subTest(method=method):

                response = getattr(self.client, method)(
                    self.dashboard_url
                )

                self.assertEqual(response.status_code, 200)

    def test_unsafe_http_methods_are_rejected(self):
        """
        The dashboard is read-only and must reject
        HTTP methods intended for state modification.
        """

        for method in ("post", "put", "patch", "delete"):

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

    def test_account_statistics_are_accurate(self):
        """Count active and inactive registered accounts."""

        response = self.client.get(self.dashboard_url)

        self.assertEqual(response.status_code, 200)

        self.assertEqual(response.context["total_users"], 4)
        self.assertEqual(response.context["active_users"], 3)
        self.assertEqual(response.context["inactive_users"], 1)

        self.assertEqual(
            response.context["total_users"],
            response.context["active_users"]
            + response.context["inactive_users"],
        )

    def test_only_pending_registrations_are_counted(self):
        """
        Approved and rejected applications must not
        contribute to the pending registration count.
        """

        response = self.client.get(self.dashboard_url)

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            StudentRegistrationRequest.objects.count(),
            4,
        )

        self.assertEqual(
            response.context["pending_registrations"],
            2,
        )

        # Compare rendered HTML independently of formatting whitespace.
        self.assertContains(
            response,
            "<strong>2 pending requests</strong>",
            html=True,
        )

    def test_zero_pending_registrations_state(self):
        """Display an appropriate zero-workload message."""

        StudentRegistrationRequest.objects.all().delete()

        response = self.client.get(self.dashboard_url)

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            response.context["pending_registrations"],
            0,
        )

        self.assertContains(response, "All caught up")

        self.assertContains(
            response,
            "No pending applications.",
        )

    def test_catalogue_statistics_are_accurate(self):
        """
        Count every catalogue entry and category, but
        include only active and available items in the
        administrative availability statistic.
        """

        response = self.client.get(self.dashboard_url)

        self.assertEqual(response.status_code, 200)

        self.assertEqual(response.context["total_items"], 8)
        self.assertEqual(response.context["available_items"], 5)
        self.assertEqual(response.context["total_categories"], 3)

        # Administrative availability is independent of
        # the catalogue's public category visibility rules.
        self.assertFalse(self.items[7].category.is_active)
        self.assertTrue(self.items[7].is_active)
        self.assertTrue(self.items[7].is_available)

    def test_recent_items_are_limited_and_ordered(self):
        """
        Return exactly the six newest entries, ordered
        by creation timestamp and descending primary key.
        """

        response = self.client.get(self.dashboard_url)

        self.assertEqual(response.status_code, 200)

        recent_items = list(
            response.context["recent_items"]
        )

        expected_ids = [
            item.pk
            for item in reversed(self.items[2:])
        ]

        self.assertEqual(len(recent_items), 6)

        self.assertEqual(
            [item.pk for item in recent_items],
            expected_ids,
        )

        # The two oldest items must not be displayed.
        self.assertNotContains(response, self.items[0].name)
        self.assertNotContains(response, self.items[1].name)

    def test_management_navigation_links_are_present(self):
        """
        Ensure all existing management modules are
        accessible through correctly reversed URLs.
        """

        response = self.client.get(self.dashboard_url)

        self.assertEqual(response.status_code, 200)

        route_names = [
            "catalog_management:item_list",
            "catalog_management:item_create",
            "catalog_management:category_list",
            "catalog_management:category_create",
            "user_management:user_list",
            "user_management:user_create",
            "registration_management:request_list",
            "catalog_management:analytics",
        ]

        for route_name in route_names:

            with self.subTest(route=route_name):

                url = reverse(route_name)

                self.assertContains(
                    response,
                    f'href="{url}"',
                )

        # Each recent item must link to its own edit page.
        for item in self.items[2:]:

            edit_url = reverse(
                "catalog_management:item_edit",
                args=[item.pk],
            )

            self.assertContains(
                response,
                f'href="{edit_url}"',
            )

    def test_account_filter_links_return_correct_accounts(self):
        """
        Verify that dashboard account filters connect
        to the actual user directory implementation.
        """

        response = self.client.get(self.dashboard_url)

        directory_url = reverse(
            "user_management:user_list"
        )

        filter_expectations = {
            "active": {
                self.administrator.pk,
                self.regular_user.pk,
                self.privileged_user.pk,
            },
            "inactive": {
                self.inactive_administrator.pk,
            },
        }

        for status, expected_ids in filter_expectations.items():

            with self.subTest(status=status):

                filtered_url = (
                    f"{directory_url}?status={status}"
                )

                self.assertContains(
                    response,
                    f'href="{filtered_url}"',
                )

                directory_response = self.client.get(
                    filtered_url
                )

                self.assertEqual(
                    directory_response.status_code,
                    200,
                )

                returned_ids = {
                    account.pk
                    for account in directory_response.context["users"]
                }

                self.assertEqual(
                    returned_ids,
                    expected_ids,
                )

                self.assertEqual(
                    directory_response.context["total_users"],
                    len(expected_ids),
                )

    def test_empty_catalogue_displays_correct_empty_state(self):
        """
        An empty catalogue must render successfully
        and provide a clear item-creation action.
        """

        CatalogItem.objects.all().delete()

        response = self.client.get(self.dashboard_url)

        self.assertEqual(response.status_code, 200)

        self.assertEqual(response.context["total_items"], 0)
        self.assertEqual(response.context["available_items"], 0)

        self.assertEqual(
            list(response.context["recent_items"]),
            [],
        )

        self.assertContains(response, "No catalogue items yet")
        self.assertContains(response, "Create First Item")

        create_url = reverse(
            "catalog_management:item_create"
        )

        self.assertContains(
            response,
            f'href="{create_url}"',
        )