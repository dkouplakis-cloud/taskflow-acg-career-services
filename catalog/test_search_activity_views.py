
"""
Integration tests for catalogue search activity.

Verify that only eligible, successful catalogue searches
generate privacy-conscious category interests.
"""

from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import DatabaseError
from django.test import TestCase
from django.urls import reverse

from .models import CatalogActivity, CatalogItem, Category


class SearchActivityViewTests(TestCase):
    """
    Verify search activity through actual HTTP requests.
    """

    @classmethod
    def setUpTestData(cls):

        User = get_user_model()

        cls.student = User.objects.create_user(
            username="search_view_student",
            email="search.view@example.com",
            password="SearchViewPassword123!",
        )

        cls.other_student = User.objects.create_user(
            username="other_search_view_student",
            email="other.search.view@example.com",
            password="OtherSearchViewPassword123!",
        )

        cls.workshops = Category.objects.create(
            name="Career Workshops",
            slug="career-workshops",
            is_active=True,
        )

        cls.interviews = Category.objects.create(
            name="Interview Skills",
            slug="interview-skills",
            parent=cls.workshops,
            is_active=True,
        )

        cls.advising = Category.objects.create(
            name="Career Advising",
            slug="career-advising",
            is_active=True,
        )

        cls.events = Category.objects.create(
            name="Employer Events",
            slug="employer-events",
            is_active=True,
        )

        cls.hidden_parent = Category.objects.create(
            name="Hidden Services",
            slug="hidden-services",
            is_active=False,
        )

        cls.hidden_child = Category.objects.create(
            name="Hidden Child",
            slug="hidden-child",
            parent=cls.hidden_parent,
            is_active=True,
        )

        cls.interview = cls.create_item(
            name="Interview Preparation Workshop",
            slug="interview-preparation-workshop",
            category=cls.interviews,
            description="Career development interview practice.",
        )

        cls.negotiation = cls.create_item(
            name="Salary Negotiation Workshop",
            slug="salary-negotiation-workshop",
            category=cls.interviews,
            description="Career development negotiation skills.",
            price="15.00",
            delivery_format="online",
        )

        cls.guidance = cls.create_item(
            name="Individual Career Guidance",
            slug="individual-career-guidance",
            category=cls.advising,
            description="Career development through guidance.",
        )

        cls.networking = cls.create_item(
            name="Professional Networking",
            slug="professional-networking",
            category=cls.events,
            description="Career development networking.",
        )

        cls.cv = cls.create_item(
            name="CV Writing Workshop",
            slug="cv-writing-workshop",
            category=cls.workshops,
            description="Career development application skills.",
        )

        cls.hidden = cls.create_item(
            name="Confidential Training",
            slug="confidential-training",
            category=cls.hidden_child,
            description="Restricted service.",
        )

        cls.inactive = cls.create_item(
            name="Inactive Training",
            slug="inactive-training",
            category=cls.interviews,
            is_active=False,
        )

        cls.unavailable = cls.create_item(
            name="Unavailable Training",
            slug="unavailable-training",
            category=cls.interviews,
            is_available=False,
        )

    @classmethod
    def create_item(
        cls,
        *,
        name,
        slug,
        category,
        description="Professional development service.",
        price="0.00",
        delivery_format="in_person",
        is_active=True,
        is_available=True,
    ):
        """
        Create isolated catalogue fixtures for HTTP tests.
        """

        return CatalogItem.objects.create(
            name=name,
            slug=slug,
            category=category,
            description=description,
            image=f"catalog/items/{slug}.jpg",
            price=Decimal(price),
            delivery_format=delivery_format,
            is_active=is_active,
            is_available=is_available,
        )

    def setUp(self):

        self.url = reverse("catalog:list")

        self.client.force_login(self.student)

    def activities(self):
        """
        Return search activity records only.
        """

        return CatalogActivity.objects.filter(
            activity_type=CatalogActivity.ActivityType.SEARCH,
        )

    def assert_category_interests(self, *categories):

        self.assertSetEqual(
            set(
                self.activities()
                .filter(user=self.student)
                .values_list("search_query", flat=True)
            ),
            {
                f"category:{category.pk}"
                for category in categories
            },
        )

    def test_authenticated_keyword_search_is_recorded(self):

        response = self.client.get(
            self.url,
            {"q": "Interview Preparation"},
        )

        self.assertEqual(response.status_code, 200)

        self.assert_category_interests(self.interviews)

        self.assertEqual(self.activities().count(), 1)

        self.assertTrue(
            self.activities().filter(
                item__isnull=True,
            ).exists()
        )

    def test_description_search_is_recorded(self):

        response = self.client.get(
            self.url,
            {"q": "negotiation skills"},
        )

        self.assertEqual(response.status_code, 200)

        self.assert_category_interests(self.interviews)

    def test_anonymous_search_is_not_recorded(self):

        self.client.logout()

        response = self.client.get(
            self.url,
            {"q": "Interview Preparation"},
        )

        self.assertEqual(response.status_code, 200)

        self.assertFalse(self.activities().exists())

    def test_no_result_search_is_not_recorded(self):

        response = self.client.get(
            self.url,
            {"q": "xyznonexistent123"},
        )

        self.assertEqual(response.status_code, 200)

        self.assertFalse(self.activities().exists())

    def test_blank_search_is_not_recorded(self):

        response = self.client.get(
            self.url,
            {"q": "   "},
        )

        self.assertEqual(response.status_code, 200)

        self.assertFalse(self.activities().exists())

    def test_category_only_filter_is_not_recorded(self):

        response = self.client.get(
            self.url,
            {"category": self.interviews.slug},
        )

        self.assertEqual(response.status_code, 200)

        self.assertFalse(self.activities().exists())

    def test_price_only_filter_is_not_recorded(self):

        response = self.client.get(
            self.url,
            {"max_price": "0"},
        )

        self.assertEqual(response.status_code, 200)

        self.assertFalse(self.activities().exists())

    def test_invalid_filters_prevent_activity(self):

        response = self.client.get(
            self.url,
            {
                "q": "Interview Preparation",
                "min_price": "not-a-price",
            },
        )

        self.assertEqual(response.status_code, 200)

        self.assertFalse(self.activities().exists())

    def test_search_respects_selected_category(self):

        response = self.client.get(
            self.url,
            {
                "q": "Career development",
                "category": self.workshops.slug,
            },
        )

        self.assertEqual(response.status_code, 200)

        self.assert_category_interests(
            self.workshops,
            self.interviews,
        )

    def test_search_respects_price_filter(self):

        response = self.client.get(
            self.url,
            {
                "q": "Career development",
                "min_price": "10",
            },
        )

        self.assertEqual(response.status_code, 200)

        self.assert_category_interests(self.interviews)

    def test_search_respects_delivery_format(self):

        response = self.client.get(
            self.url,
            {
                "q": "Career development",
                "delivery_format": "online",
            },
        )

        self.assertEqual(response.status_code, 200)

        self.assert_category_interests(self.interviews)

    def test_explicit_pagination_is_not_recorded(self):

        for page in ("1", "2", "", "invalid"):

            with self.subTest(page=page):

                response = self.client.get(
                    self.url,
                    {
                        "q": "Interview Preparation",
                        "page": page,
                    },
                )

                self.assertEqual(response.status_code, 200)

                self.assertFalse(
                    self.activities().exists()
                )

    def test_head_request_is_not_recorded(self):

        response = self.client.head(
            self.url,
            {"q": "Interview Preparation"},
        )

        self.assertEqual(response.status_code, 200)

        self.assertFalse(self.activities().exists())

    def test_post_request_is_not_recorded(self):

        response = self.client.post(
            f"{self.url}?q=Interview+Preparation",
            {},
        )

        # POST must not generate search activity,
        # regardless of the catalogue's response policy.
        self.assertIn(response.status_code, (200, 405))

        self.assertFalse(self.activities().exists())

    def test_hidden_services_do_not_generate_activity(self):

        response = self.client.get(
            self.url,
            {"q": "Confidential Training"},
        )

        self.assertEqual(response.status_code, 200)

        self.assertFalse(self.activities().exists())

    def test_inactive_and_unavailable_services_are_excluded(self):

        for keyword in (
            "Inactive Training",
            "Unavailable Training",
        ):

            with self.subTest(keyword=keyword):

                response = self.client.get(
                    self.url,
                    {"q": keyword},
                )

                self.assertEqual(response.status_code, 200)

                self.assertFalse(
                    self.activities().exists()
                )

    def test_broad_search_is_not_recorded(self):

        response = self.client.get(
            self.url,
            {"q": "Career development"},
        )

        self.assertEqual(response.status_code, 200)

        self.assertFalse(self.activities().exists())

    def test_repeated_search_does_not_duplicate_activity(self):

        for keyword in (
            "Interview Preparation",
            "Salary Negotiation",
            "Interview Preparation",
        ):

            response = self.client.get(
                self.url,
                {"q": keyword},
            )

            self.assertEqual(response.status_code, 200)

        self.assertEqual(self.activities().count(), 1)

        self.assert_category_interests(self.interviews)

    def test_forged_account_identifier_is_ignored(self):

        response = self.client.get(
            self.url,
            {
                "q": "Interview Preparation",
                "user_id": self.other_student.pk,
            },
        )

        self.assertEqual(response.status_code, 200)

        self.assert_category_interests(self.interviews)

        self.assertFalse(
            self.activities().filter(
                user=self.other_student,
            ).exists()
        )

    def test_search_considers_results_beyond_first_page(self):

        # All nine of these services sort before the
        # service belonging to the advising category.
        for index in range(9):

            self.create_item(
                name=f"AAA Focused Service {index}",
                slug=f"focused-service-{index}",
                category=self.interviews,
                description="Unique focused search phrase.",
            )

        self.create_item(
            name="ZZZ Focused Service",
            slug="focused-service-last",
            category=self.advising,
            description="Unique focused search phrase.",
        )

        response = self.client.get(
            self.url,
            {"q": "Unique focused search phrase"},
        )

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            response.context["page_obj"].paginator.count,
            10,
        )

        self.assertEqual(
            len(response.context["page_obj"].object_list),
            9,
        )

        self.assert_category_interests(
            self.interviews,
            self.advising,
        )

    def test_persistence_failure_preserves_catalogue_access(self):

        with patch(
            "catalog.activity.CatalogActivity.objects.bulk_create",
            side_effect=DatabaseError(
                "Simulated search activity failure"
            ),
        ):

            with self.assertLogs(
                "catalog.activity",
                level="ERROR",
            ):

                response = self.client.get(
                    self.url,
                    {"q": "Interview Preparation"},
                )

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            response.context["total_items"],
            1,
        )

        self.assertFalse(self.activities().exists())