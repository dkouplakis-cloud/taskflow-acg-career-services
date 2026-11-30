
"""
Automated tests for search-based career service
recommendations.

Verify preference scoring, account isolation,
signal deduplication, visibility, expiration,
explanation accuracy and HTTP integration.
"""

from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import (
    CatalogActivity,
    CatalogItem,
    CatalogRating,
    Category,
)
from .recommendation_services import get_recommendations


class SearchRecommendationTests(TestCase):
    """
    Verify search-based recommendation behaviour.
    """

    @classmethod
    def setUpTestData(cls):

        User = get_user_model()

        cls.student = User.objects.create_user(
            username="search_recommendation_student",
            email="search.recommendation@example.com",
            password="SearchRecommendationTest123!",
        )

        cls.other_student = User.objects.create_user(
            username="other_recommendation_student",
            email="other.recommendation@example.com",
            password="OtherRecommendationTest123!",
        )

        cls.interviews = Category.objects.create(
            name="Interview Skills",
            slug="interview-skills",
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

        cls.interview = cls.create_item(
            name="Interview Preparation Workshop",
            slug="interview-preparation-workshop",
            category=cls.interviews,
        )

        cls.negotiation = cls.create_item(
            name="Salary Negotiation Workshop",
            slug="salary-negotiation-workshop",
            category=cls.interviews,
        )

        cls.guidance = cls.create_item(
            name="Individual Career Guidance",
            slug="individual-career-guidance",
            category=cls.advising,
        )

        cls.planning = cls.create_item(
            name="Career Planning Session",
            slug="career-planning-session",
            category=cls.advising,
        )

        cls.networking = cls.create_item(
            name="Employer Networking Event",
            slug="employer-networking-event",
            category=cls.events,
        )

    @classmethod
    def create_item(cls, *, name, slug, category):

        return CatalogItem.objects.create(
            name=name,
            slug=slug,
            category=category,
            description="Career development service.",
            image=f"catalog/items/{slug}.jpg",
            price=Decimal("0.00"),
            delivery_format="in_person",
            is_active=True,
            is_available=True,
        )

    def create_search(
        self,
        *,
        category,
        user=None,
        days_ago=0,
    ):
        """
        Create a controlled search-interest record.
        """

        activity = CatalogActivity.objects.create(
            user=user or self.student,
            activity_type=CatalogActivity.ActivityType.SEARCH,
            search_query=f"category:{category.pk}",
        )

        if days_ago:

            CatalogActivity.objects.filter(
                pk=activity.pk,
            ).update(
                created_at=(
                    timezone.now()
                    - timedelta(days=days_ago)
                ),
            )

        return activity

    def recommendations_by_id(self):
        """
        Retrieve recommendations indexed by item ID.
        """

        return {
            recommendation["item"].pk: recommendation
            for recommendation in get_recommendations(
                user=self.student,
            )
        }

    def assert_preference(
        self,
        *,
        item,
        score,
        reason=None,
    ):
        """
        Verify the preference score and explanation.
        """

        recommendation = self.recommendations_by_id()[
            item.pk
        ]

        self.assertEqual(
            recommendation["item"].preference_score,
            score,
        )

        self.assertEqual(
            recommendation["is_personalized"],
            score > 0,
        )

        if reason is not None:

            self.assertEqual(
                recommendation["reason"],
                reason,
            )

    def test_search_interest_prioritizes_matching_category(self):

        self.create_search(
            category=self.interviews,
        )

        recommendations = get_recommendations(
            user=self.student,
        )

        self.assertSetEqual(
            {
                entry["item"].pk
                for entry in recommendations[:2]
            },
            {
                self.interview.pk,
                self.negotiation.pk,
            },
        )

        self.assert_preference(
            item=self.negotiation,
            score=2,
            reason="Based on your recent searches",
        )

        self.assert_preference(
            item=self.guidance,
            score=0,
        )

    def test_repeated_searches_do_not_inflate_score(self):

        for _ in range(10):

            self.create_search(
                category=self.interviews,
            )

        self.assert_preference(
            item=self.negotiation,
            score=2,
            reason="Based on your recent searches",
        )

    def test_expired_search_interest_is_ignored(self):

        self.create_search(
            category=self.interviews,
            days_ago=31,
        )

        self.assert_preference(
            item=self.negotiation,
            score=0,
            reason="Explore a new career opportunity",
        )

    def test_recent_search_interest_remains_valid(self):

        self.create_search(
            category=self.interviews,
            days_ago=29,
        )

        self.assert_preference(
            item=self.negotiation,
            score=2,
        )

    def test_other_accounts_searches_do_not_influence_ranking(self):

        self.create_search(
            category=self.interviews,
            user=self.other_student,
        )

        self.assert_preference(
            item=self.negotiation,
            score=0,
        )

    def test_malformed_and_legacy_tokens_are_ignored(self):

        invalid_tokens = (
            "interview preparation",
            "category:",
            "category:invalid",
            "category:-1",
            "category:0",
            "category:999999",
            f"category:0{self.interviews.pk}",
            f"category:{self.interviews.pk}:extra",
        )

        for token in invalid_tokens:

            CatalogActivity.objects.create(
                user=self.student,
                activity_type=(
                    CatalogActivity.ActivityType.SEARCH
                ),
                search_query=token,
            )

        self.assert_preference(
            item=self.negotiation,
            score=0,
        )

    def test_item_linked_search_record_is_ignored(self):

        CatalogActivity.objects.create(
            user=self.student,
            item=self.interview,
            activity_type=CatalogActivity.ActivityType.SEARCH,
            search_query=f"category:{self.interviews.pk}",
        )

        self.assert_preference(
            item=self.negotiation,
            score=0,
        )

    def test_hidden_category_interests_are_ignored(self):

        self.create_search(
            category=self.interviews,
        )

        hidden_parent = Category.objects.create(
            name="Hidden Parent",
            slug="hidden-parent",
            is_active=False,
        )

        self.interviews.parent = hidden_parent

        self.interviews.save(
            update_fields=["parent"],
        )

        recommendations = self.recommendations_by_id()

        self.assertNotIn(
            self.interview.pk,
            recommendations,
        )

        self.assertNotIn(
            self.negotiation.pk,
            recommendations,
        )

        for recommendation in recommendations.values():

            self.assertEqual(
                recommendation["item"].preference_score,
                0,
            )

    def test_search_and_rating_preferences_are_combined(self):

        self.create_search(
            category=self.interviews,
        )

        CatalogRating.objects.create(
            user=self.student,
            item=self.interview,
            score=5,
        )

        self.assert_preference(
            item=self.negotiation,
            score=6,
            reason="Similar to services you rated highly",
        )

        self.assertNotIn(
            self.interview.pk,
            self.recommendations_by_id(),
        )

    def test_search_and_browsing_preferences_are_combined(self):

        self.create_search(
            category=self.interviews,
        )

        CatalogActivity.objects.create(
            user=self.student,
            item=self.interview,
            activity_type=CatalogActivity.ActivityType.VIEW,
        )

        self.assert_preference(
            item=self.negotiation,
            score=3,
            reason="Based on your recent browsing",
        )

        self.assertNotIn(
            self.interview.pk,
            self.recommendations_by_id(),
        )

    def test_search_signal_limit_is_enforced(self):

        self.create_search(
            category=self.interviews,
            days_ago=3,
        )

        self.create_search(
            category=self.advising,
            days_ago=2,
        )

        self.create_search(
            category=self.events,
            days_ago=1,
        )

        # Use a smaller limit to verify the configured
        # signal boundary and most-recent-first selection.
        with patch(
            "catalog.recommendation_services.MAX_SEARCH_SIGNALS",
            2,
        ):

            self.assert_preference(
                item=self.negotiation,
                score=0,
            )

            self.assert_preference(
                item=self.guidance,
                score=2,
            )

            self.assert_preference(
                item=self.networking,
                score=2,
            )

    def test_search_does_not_override_candidate_visibility(self):

        self.create_search(
            category=self.interviews,
        )

        self.interview.is_available = False

        self.interview.save(
            update_fields=["is_available"],
        )

        self.assertNotIn(
            self.interview.pk,
            self.recommendations_by_id(),
        )

        self.assert_preference(
            item=self.negotiation,
            score=2,
        )

    def test_search_updates_catalogue_and_dashboard_recommendations(self):

        self.client.force_login(
            self.student,
        )

        catalogue_url = reverse("catalog:list")

        search_response = self.client.get(
            catalogue_url,
            {
                "q": "Interview Preparation",
            },
        )

        self.assertEqual(
            search_response.status_code,
            200,
        )

        self.assertEqual(
            search_response.context["recommendations"],
            [],
        )

        self.assertTrue(
            CatalogActivity.objects.filter(
                user=self.student,
                activity_type=(
                    CatalogActivity.ActivityType.SEARCH
                ),
                search_query=(
                    f"category:{self.interviews.pk}"
                ),
            ).exists()
        )

        # Returning to the unfiltered catalogue should
        # now expose the updated recommendation ranking.
        catalogue_response = self.client.get(
            catalogue_url,
        )

        self.assertEqual(
            catalogue_response.status_code,
            200,
        )

        catalogue_recommendations = (
            catalogue_response.context["recommendations"]
        )

        self.assertSetEqual(
            {
                entry["item"].pk
                for entry in catalogue_recommendations[:2]
            },
            {
                self.interview.pk,
                self.negotiation.pk,
            },
        )

        self.assertContains(
            catalogue_response,
            "Based on your recent searches",
        )

        # The personal dashboard must use the same
        # recommendation service and account interests.
        dashboard_response = self.client.get(
            reverse("profile:dashboard"),
        )

        self.assertEqual(
            dashboard_response.status_code,
            200,
        )

        self.assertContains(
            dashboard_response,
            "Based on your recent searches",
        )