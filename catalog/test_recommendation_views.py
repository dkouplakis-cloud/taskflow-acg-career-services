
"""
HTTP-level tests for catalogue recommendations.

Verify personalization, authentication, catalogue
visibility, search compatibility and response privacy.
"""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import (
    CatalogActivity,
    CatalogItem,
    Category,
)


class RecommendationViewTests(TestCase):
    """
    Verify recommendations within the public catalogue.
    """

    @classmethod
    def setUpTestData(cls):
        """Create isolated accounts and catalogue records."""

        User = get_user_model()

        cls.user = User.objects.create_user(
            username="catalogue_recommendation_student"
        )

        cls.other_user = User.objects.create_user(
            username="other_catalogue_student"
        )

        cls.workshops = Category.objects.create(
            name="Career Workshops",
            slug="career-workshops",
            is_active=True,
        )

        cls.resources = Category.objects.create(
            name="Career Resources",
            slug="career-resources",
            is_active=True,
        )

        cls.viewed_item = cls.create_item(
            "CV Writing Workshop",
            "cv-writing-workshop",
            cls.workshops,
        )

        cls.related_item = cls.create_item(
            "Interview Preparation Workshop",
            "interview-preparation-workshop",
            cls.workshops,
        )

        cls.unrelated_item = cls.create_item(
            "Career Planning Guide",
            "career-planning-guide",
            cls.resources,
        )

        # Each account has independent browsing interests.
        CatalogActivity.objects.create(
            user=cls.user,
            item=cls.viewed_item,
            activity_type=CatalogActivity.ActivityType.VIEW,
        )

        CatalogActivity.objects.create(
            user=cls.other_user,
            item=cls.unrelated_item,
            activity_type=CatalogActivity.ActivityType.VIEW,
        )

    @staticmethod
    def create_item(name, slug, category):
        """Create a publicly available test service."""

        return CatalogItem.objects.create(
            name=name,
            slug=slug,
            category=category,
            description="Career development opportunity.",
            image="catalog/items/test.jpg",
            is_active=True,
            is_available=True,
        )

    def setUp(self):
        """Authenticate the primary student account."""

        self.catalogue_url = reverse("catalog:list")

        self.client.force_login(self.user)

    def assert_recommendations_hidden(self, response):
        """Verify backend and rendered recommendation absence."""

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            response.context["recommendations"],
            [],
        )

        self.assertNotContains(
            response,
            "Recommended for You",
        )

        self.assertTemplateNotUsed(
            response,
            "catalog/_recommendations.html",
        )

    def test_anonymous_catalogue_has_no_recommendations(self):
        """Keep ordinary public browsing available."""

        self.client.logout()

        response = self.client.get(self.catalogue_url)

        self.assert_recommendations_hidden(response)

        self.assertContains(
            response,
            self.related_item.name,
        )

    def test_authenticated_catalogue_shows_recommendations(self):
        """Render recommendations based on personal history."""

        response = self.client.get(self.catalogue_url)

        self.assertEqual(response.status_code, 200)

        recommendations = response.context["recommendations"]

        self.assertEqual(
            recommendations[0]["item"].pk,
            self.related_item.pk,
        )

        self.assertTrue(
            recommendations[0]["is_personalized"]
        )

        self.assertTemplateUsed(
            response,
            "catalog/_recommendations.html",
        )

        self.assertContains(
            response,
            "Recommended for You",
        )

        self.assertContains(
            response,
            "Based on your recent browsing",
        )

    def test_forged_account_identifier_is_ignored(self):
        """Never select an account from query parameters."""

        response = self.client.get(
            self.catalogue_url,
            {"user_id": self.other_user.pk},
        )

        self.assertEqual(response.status_code, 200)

        recommendations = response.context["recommendations"]

        self.assertEqual(
            recommendations[0]["item"].pk,
            self.related_item.pk,
        )

        self.assertTrue(
            recommendations[0]["is_personalized"]
        )

    def test_other_accounts_history_is_not_used(self):
        """Exclude another account's personal interest signals."""

        response = self.client.get(self.catalogue_url)

        recommendations = {
            result["item"].pk: result
            for result in response.context["recommendations"]
        }

        self.assertIn(
            self.unrelated_item.pk,
            recommendations,
        )

        self.assertFalse(
            recommendations[
                self.unrelated_item.pk
            ]["is_personalized"]
        )

    def test_keyword_search_hides_recommendations(self):
        """Keep search results independent of recommendations."""

        response = self.client.get(
            self.catalogue_url,
            {"q": "Interview"},
        )

        self.assert_recommendations_hidden(response)

        self.assertEqual(
            [item.pk for item in response.context["items"]],
            [self.related_item.pk],
        )

    def test_category_filter_hides_recommendations(self):
        """Preserve intentional category browsing."""

        response = self.client.get(
            self.catalogue_url,
            {"category": self.workshops.slug},
        )

        self.assert_recommendations_hidden(response)

        self.assertEqual(
            response.context["total_items"],
            2,
        )

    def test_zero_minimum_price_hides_recommendations(self):
        """Treat zero as a valid active filter."""

        response = self.client.get(
            self.catalogue_url,
            {"min_price": "0"},
        )

        self.assert_recommendations_hidden(response)

        self.assertTrue(
            response.context["filter_form"].is_valid()
        )

    def test_maximum_price_hides_recommendations(self):
        """Keep price-filtered results independent."""

        response = self.client.get(
            self.catalogue_url,
            {"max_price": "50"},
        )

        self.assert_recommendations_hidden(response)

        self.assertTrue(
            response.context["filter_form"].is_valid()
        )

    def test_delivery_format_hides_recommendations(self):
        """Preserve delivery-format filtering."""

        response = self.client.get(
            self.catalogue_url,
            {
                "delivery_format":
                    self.viewed_item.delivery_format,
            },
        )

        self.assert_recommendations_hidden(response)

        self.assertTrue(
            response.context["filter_form"].is_valid()
        )

    def test_invalid_filters_hide_recommendations(self):
        """Do not show suggestions instead of validation errors."""

        response = self.client.get(
            self.catalogue_url,
            {"min_price": "invalid"},
        )

        self.assert_recommendations_hidden(response)

        self.assertFalse(
            response.context["filter_form"].is_valid()
        )

        self.assertEqual(
            response.context["total_items"],
            0,
        )

    def test_pagination_hides_recommendations(self):
        """Avoid repeating recommendations on paginated results."""

        # Create enough services for a genuine second page.
        for number in range(8):
            self.create_item(
                f"Additional Service {number}",
                f"additional-service-{number}",
                self.resources,
            )

        for page_number in (1, 2):

            with self.subTest(page=page_number):

                response = self.client.get(
                    self.catalogue_url,
                    {"page": page_number},
                )

                self.assert_recommendations_hidden(response)

                self.assertEqual(
                    response.context["page_obj"].number,
                    page_number,
                )

    def test_empty_filters_preserve_recommendations(self):
        """Allow personalization when no actual filters apply."""

        response = self.client.get(
            self.catalogue_url,
            {
                "q": "",
                "category": "",
                "min_price": "",
                "max_price": "",
                "delivery_format": "",
            },
        )

        self.assertEqual(response.status_code, 200)

        self.assertTrue(
            response.context["recommendations"]
        )

        self.assertContains(
            response,
            "Recommended for You",
        )

    def test_no_eligible_items_hides_component(self):
        """Avoid displaying an empty recommendation panel."""

        CatalogItem.objects.exclude(
            pk=self.viewed_item.pk
        ).update(is_available=False)

        response = self.client.get(self.catalogue_url)

        self.assert_recommendations_hidden(response)

    def test_hidden_category_items_are_not_recommended(self):
        """Respect inactive category ancestor restrictions."""

        parent = Category.objects.create(
            name="Inactive Parent",
            slug="inactive-parent",
            is_active=False,
        )

        child = Category.objects.create(
            name="Active Child",
            slug="active-child",
            parent=parent,
            is_active=True,
        )

        hidden_item = self.create_item(
            "Hidden Career Service",
            "hidden-career-service",
            child,
        )

        response = self.client.get(self.catalogue_url)

        result_ids = {
            result["item"].pk
            for result in response.context["recommendations"]
        }

        self.assertNotIn(
            hidden_item.pk,
            result_ids,
        )

        self.assertNotContains(
            response,
            hidden_item.name,
        )

    def test_catalogue_responses_are_not_cacheable(self):
        """Prevent cross-account reuse of personalized pages."""

        for authenticated in (True, False):

            with self.subTest(authenticated=authenticated):

                if not authenticated:
                    self.client.logout()

                response = self.client.get(
                    self.catalogue_url
                )

                self.assertEqual(
                    response.status_code,
                    200,
                )

                cache_control = response.headers.get(
                    "Cache-Control",
                    "",
                ).lower()

                self.assertIn("no-store", cache_control)
                self.assertIn("no-cache", cache_control)
                self.assertIn("private", cache_control)
                self.assertIn("max-age=0", cache_control)

    def test_head_request_does_not_generate_recommendations(self):
        """Restrict recommendation generation to GET requests."""

        response = self.client.head(self.catalogue_url)

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            response.context["recommendations"],
            [],
        )