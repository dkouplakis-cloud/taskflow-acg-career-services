
"""
Regression tests for personalized recommendations.

Verify personalization, account isolation, catalogue
visibility, fallback ranking and bounded results.
"""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import PermissionDenied
from django.test import TestCase
from django.utils import timezone

from .models import (
    CatalogActivity,
    CatalogItem,
    CatalogRating,
)
from .recommendation_services import (
    RECOMMENDATION_LIMIT,
    get_recommendations,
)


class RecommendationServiceTests(TestCase):
    """
    Verify recommendation ranking and security boundaries.
    """

    @classmethod
    def setUpTestData(cls):
        """Create isolated users and career services."""

        from .models import Category

        User = get_user_model()

        cls.user = User.objects.create_user(
            username="recommendation_student"
        )

        cls.other_user = User.objects.create_user(
            username="other_recommendation_student"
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

        cls.cv = cls.create_item(
            "CV Writing Workshop",
            "cv-writing-workshop",
            cls.workshops,
        )

        cls.interview = cls.create_item(
            "Interview Preparation",
            "interview-preparation",
            cls.workshops,
        )

        cls.guide = cls.create_item(
            "Career Planning Guide",
            "career-planning-guide",
            cls.resources,
        )

        cls.toolkit = cls.create_item(
            "Professional Toolkit",
            "professional-toolkit",
            cls.resources,
        )

    @staticmethod
    def create_item(name, slug, category):
        """Create an available catalogue service."""

        return CatalogItem.objects.create(
            name=name,
            slug=slug,
            description="Career development opportunity.",
            category=category,
            image="catalog/items/test.jpg",
            is_active=True,
            is_available=True,
        )

    def record_view(self, item, user=None):
        """Record a service visit for a selected account."""

        return CatalogActivity.objects.create(
            user=user or self.user,
            item=item,
            activity_type=CatalogActivity.ActivityType.VIEW,
        )

    def recommendations(self):
        """Retrieve recommendations for the test account."""

        return get_recommendations(user=self.user)

    def test_browsing_history_personalizes_results(self):
        """Prioritize services in a recently viewed category."""

        self.record_view(self.cv)

        results = self.recommendations()

        self.assertEqual(
            results[0]["item"].pk,
            self.interview.pk,
        )

        self.assertTrue(
            results[0]["is_personalized"]
        )

        self.assertEqual(
            results[0]["reason"],
            "Based on your recent browsing",
        )

    def test_repeated_views_do_not_inflate_preferences(self):
        """Count each recently viewed service only once."""

        for _ in range(10):
            self.record_view(self.cv)

        results = self.recommendations()

        self.assertEqual(
            results[0]["item"].pk,
            self.interview.pk,
        )

        self.assertEqual(
            results[0]["item"].preference_score,
            1,
        )

    def test_positive_rating_outweighs_browsing(self):
        """Prioritize explicit positive feedback over views."""

        self.record_view(self.guide)

        CatalogRating.objects.create(
            user=self.user,
            item=self.cv,
            score=5,
        )

        results = self.recommendations()

        self.assertEqual(
            results[0]["item"].pk,
            self.interview.pk,
        )

        self.assertEqual(
            results[0]["item"].preference_score,
            4,
        )

        self.assertEqual(
            results[0]["reason"],
            "Similar to services you rated highly",
        )

    def test_low_rating_supersedes_browsing_signal(self):
        """Do not treat a poorly rated visit as positive interest."""

        self.record_view(self.cv)

        CatalogRating.objects.create(
            user=self.user,
            item=self.cv,
            score=1,
        )

        results = self.recommendations()

        self.assertFalse(
            any(
                result["is_personalized"]
                for result in results
            )
        )

    def test_other_users_activity_is_not_used(self):
        """Prevent cross-account personalization."""

        self.record_view(
            self.cv,
            user=self.other_user,
        )

        results = self.recommendations()

        self.assertFalse(
            any(
                result["is_personalized"]
                for result in results
            )
        )

    def test_new_user_receives_community_fallback(self):
        """Provide useful suggestions without personal history."""

        CatalogRating.objects.create(
            user=self.other_user,
            item=self.interview,
            score=5,
        )

        results = self.recommendations()

        self.assertEqual(
            results[0]["item"].pk,
            self.interview.pk,
        )

        self.assertFalse(
            results[0]["is_personalized"]
        )

        self.assertEqual(
            results[0]["reason"],
            "Positive community feedback",
        )

    def test_viewed_and_rated_services_are_excluded(self):
        """Recommend new services rather than familiar items."""

        self.record_view(self.cv)

        CatalogRating.objects.create(
            user=self.user,
            item=self.guide,
            score=4,
        )

        result_ids = {
            result["item"].pk
            for result in self.recommendations()
        }

        self.assertNotIn(self.cv.pk, result_ids)
        self.assertNotIn(self.guide.pk, result_ids)

    def test_old_browsing_activity_is_ignored(self):
        """Restrict implicit preferences to recent activity."""

        activity = self.record_view(self.cv)

        CatalogActivity.objects.filter(
            pk=activity.pk
        ).update(
            created_at=(
                timezone.now()
                - timedelta(days=31)
            )
        )

        results = self.recommendations()

        self.assertFalse(
            any(
                result["is_personalized"]
                for result in results
            )
        )

    def test_inactive_and_unavailable_items_are_excluded(self):
        """Respect the public catalogue visibility policy."""

        CatalogItem.objects.filter(
            pk=self.cv.pk
        ).update(is_active=False)

        CatalogItem.objects.filter(
            pk=self.guide.pk
        ).update(is_available=False)

        result_ids = {
            result["item"].pk
            for result in self.recommendations()
        }

        self.assertNotIn(self.cv.pk, result_ids)
        self.assertNotIn(self.guide.pk, result_ids)

    def test_hidden_category_hierarchy_is_excluded(self):
        """Exclude services with an inactive category ancestor."""

        from .models import Category

        parent = Category.objects.create(
            name="Hidden Parent",
            slug="hidden-parent",
            is_active=False,
        )

        Category.objects.filter(
            pk=self.workshops.pk
        ).update(parent=parent)

        result_ids = {
            result["item"].pk
            for result in self.recommendations()
        }

        self.assertNotIn(self.cv.pk, result_ids)
        self.assertNotIn(self.interview.pk, result_ids)

    def test_hidden_services_do_not_influence_preferences(self):
        """Ignore ratings of services that are no longer visible."""

        CatalogRating.objects.create(
            user=self.user,
            item=self.cv,
            score=5,
        )

        CatalogItem.objects.filter(
            pk=self.cv.pk
        ).update(is_active=False)

        results = self.recommendations()

        self.assertFalse(
            any(
                result["is_personalized"]
                for result in results
            )
        )

    def test_recommendation_limit_is_enforced(self):
        """Return at most six distinct recommendations."""

        for number in range(10):

            self.create_item(
                f"Additional Service {number}",
                f"additional-service-{number}",
                self.resources,
            )

        results = self.recommendations()

        result_ids = {
            result["item"].pk
            for result in results
        }

        self.assertEqual(
            len(results),
            RECOMMENDATION_LIMIT,
        )

        self.assertEqual(
            len(result_ids),
            RECOMMENDATION_LIMIT,
        )

    def test_empty_catalogue_returns_empty_results(self):
        """Handle the absence of eligible services safely."""

        CatalogItem.objects.all().update(
            is_available=False
        )

        self.assertEqual(
            self.recommendations(),
            [],
        )

    def test_anonymous_account_is_rejected(self):
        """Prevent unauthorized personal recommendation access."""

        with self.assertRaises(PermissionDenied):

            get_recommendations(
                user=AnonymousUser()
            )

    def test_inactive_account_is_rejected(self):
        """Require an active account."""

        self.user.is_active = False

        with self.assertRaises(PermissionDenied):

            get_recommendations(
                user=self.user
            )