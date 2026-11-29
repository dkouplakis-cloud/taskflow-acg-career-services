
"""
HTTP-level regression tests for asynchronous catalogue ratings.

Verify authentication, CSRF protection, input validation,
catalogue visibility, response contracts, account isolation
and transactional database consistency.
"""

import re

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import DatabaseError
from django.test import Client, TestCase
from django.urls import reverse

from core.account_identity import AccountIdentityBusyError
from core.models import UserProfile

from .models import (
    Category,
    CatalogItem,
    CatalogRating,
)


class CatalogRatingViewTests(TestCase):
    """
    Exercise the rating endpoint through Django's
    complete HTTP request and middleware lifecycle.
    """

    @classmethod
    def setUpTestData(cls):
        """Create isolated accounts and catalogue data."""

        User = get_user_model()

        cls.user = User.objects.create_user(
            username="rating_http_student"
        )

        cls.other_user = User.objects.create_user(
            username="other_rating_http_student"
        )

        cls.parent = Category.objects.create(
            name="Career Development",
            slug="career-development",
            is_active=True,
        )

        cls.category = Category.objects.create(
            name="Career Workshops",
            slug="career-workshops",
            parent=cls.parent,
            is_active=True,
        )

        cls.item = CatalogItem.objects.create(
            name="CV Writing Workshop",
            slug="cv-writing-workshop",
            description="Develop professional CV skills.",
            category=cls.category,
            image="catalog/items/test-cv.jpg",
            is_active=True,
            is_available=True,
        )

        cls.url = reverse(
            "catalog:submit_rating",
            kwargs={"slug": cls.item.slug},
        )

    def setUp(self):
        """Authenticate the default test client."""

        self.client.force_login(self.user)

    def test_create_rating_returns_201(self):
        """Create a rating and return the expected JSON."""

        response = self.client.post(
            self.url,
            {"score": "5"},
        )

        self.assertEqual(response.status_code, 201)

        self.assertEqual(
            response["Content-Type"],
            "application/json",
        )

        self.assertEqual(
            response.json(),
            {
                "success": True,
                "created": True,
                "message": "Your rating has been submitted.",
                "rating": {
                    "user_score": 5,
                    "average": 5.0,
                    "count": 1,
                },
            },
        )

        rating = CatalogRating.objects.get()

        self.assertEqual(rating.user_id, self.user.pk)
        self.assertEqual(rating.item_id, self.item.pk)
        self.assertEqual(rating.score, 5)

    def test_update_rating_returns_200(self):
        """Update an existing rating without duplication."""

        original = CatalogRating.objects.create(
            user=self.user,
            item=self.item,
            score=3,
            review="Existing written review.",
        )

        response = self.client.post(
            self.url,
            {"score": "5"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["created"])

        self.assertEqual(
            response.json()["rating"]["user_score"],
            5,
        )

        self.assertEqual(CatalogRating.objects.count(), 1)

        original.refresh_from_db()

        self.assertEqual(original.score, 5)
        self.assertEqual(
            original.review,
            "Existing written review.",
        )

    def test_aggregate_statistics_are_correct(self):
        """Return updated statistics across multiple users."""

        CatalogRating.objects.create(
            user=self.other_user,
            item=self.item,
            score=2,
        )

        response = self.client.post(
            self.url,
            {"score": "5"},
        )

        self.assertEqual(response.status_code, 201)

        self.assertEqual(
            response.json()["rating"],
            {
                "user_score": 5,
                "average": 3.5,
                "count": 2,
            },
        )

    def test_anonymous_request_is_rejected(self):
        """Require authentication for rating submissions."""

        self.client.logout()

        response = self.client.post(
            self.url,
            {"score": "5"},
        )

        self.assertEqual(response.status_code, 403)

        self.assertEqual(
            response.json()["code"],
            "authentication_required",
        )

        self.assertFalse(CatalogRating.objects.exists())

    def test_inactive_account_is_rejected(self):
        """Reject an account deactivated after login."""

        User = get_user_model()

        User.objects.filter(
            pk=self.user.pk
        ).update(is_active=False)

        response = self.client.post(
            self.url,
            {"score": "5"},
        )

        self.assertEqual(response.status_code, 403)
        self.assertFalse(CatalogRating.objects.exists())

    def test_revoked_session_is_rejected(self):
        """Reject a previously authenticated stale session."""

        profile = UserProfile.objects.get(
            user=self.user
        )

        UserProfile.objects.filter(
            pk=profile.pk
        ).update(
            session_generation=profile.session_generation + 1
        )

        response = self.client.post(
            self.url,
            {"score": "5"},
        )

        self.assertEqual(response.status_code, 403)
        self.assertFalse(CatalogRating.objects.exists())

    def test_forged_account_identifiers_are_ignored(self):
        """Derive rating ownership exclusively from the session."""

        other_rating = CatalogRating.objects.create(
            user=self.other_user,
            item=self.item,
            score=2,
        )

        response = self.client.post(
            self.url,
            {
                "score": "5",
                "user": self.other_user.pk,
                "user_id": self.other_user.pk,
                "rating_id": other_rating.pk,
                "item_id": "999999",
                "role": "admin",
                "is_superuser": "true",
            },
        )

        self.assertEqual(response.status_code, 201)

        other_rating.refresh_from_db()

        self.assertEqual(other_rating.score, 2)

        own_rating = CatalogRating.objects.get(
            user=self.user,
            item=self.item,
        )

        self.assertEqual(own_rating.score, 5)

    def test_invalid_scores_are_rejected(self):
        """Reject malformed, out-of-range and extreme scores."""

        invalid_scores = (
            "",
            "0",
            "6",
            "-1",
            "3.5",
            "True",
            "abc",
            "9" * 20000,
        )

        for score in invalid_scores:
            with self.subTest(score=score[:30]):

                response = self.client.post(
                    self.url,
                    {"score": score},
                )

                self.assertEqual(response.status_code, 400)

                self.assertEqual(
                    response.json()["code"],
                    "invalid_rating",
                )

                self.assertIn(
                    "score",
                    response.json()["errors"],
                )

        self.assertFalse(CatalogRating.objects.exists())

    def test_missing_score_is_rejected(self):
        """Require an explicitly supplied rating score."""

        response = self.client.post(
            self.url,
            {},
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(CatalogRating.objects.exists())

    def test_duplicate_score_parameters_are_rejected(self):
        """Reject ambiguous HTTP form submissions."""

        response = self.client.post(
            self.url,
            data="score=1&score=5",
            content_type="application/x-www-form-urlencoded",
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(CatalogRating.objects.exists())

    def test_unsupported_http_methods_are_rejected(self):
        """Prevent rating writes through non-POST requests."""

        for method in (
            "get",
            "head",
            "put",
            "patch",
            "delete",
            "options",
        ):
            with self.subTest(method=method):

                response = getattr(
                    self.client,
                    method,
                )(self.url)

                self.assertEqual(response.status_code, 405)

        self.assertFalse(CatalogRating.objects.exists())

    def test_csrf_token_is_required(self):
        """Reject requests without valid CSRF protection."""

        csrf_client = Client(
            enforce_csrf_checks=True
        )

        csrf_client.force_login(self.user)

        response = csrf_client.post(
            self.url,
            {"score": "5"},
        )

        self.assertEqual(response.status_code, 403)
        self.assertFalse(CatalogRating.objects.exists())

    def test_valid_csrf_token_is_accepted(self):
        """Accept a valid same-origin asynchronous request."""

        csrf_client = Client(
            enforce_csrf_checks=True
        )

        csrf_client.force_login(self.user)

        detail_url = reverse(
            "catalog:detail",
            kwargs={"slug": self.item.slug},
        )

        detail_response = csrf_client.get(detail_url)

        self.assertEqual(detail_response.status_code, 200)

        # Retrieve the masked token from the rendered
        # catalogue detail form, as a browser would.
        token_match = re.search(
            r'name="csrfmiddlewaretoken"\s+value="([^"]+)"',
            detail_response.content.decode(),
        )

        self.assertIsNotNone(token_match)

        response = csrf_client.post(
            self.url,
            {"score": "5"},
            HTTP_X_CSRFTOKEN=token_match.group(1),
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(CatalogRating.objects.count(), 1)

    def test_inactive_item_is_rejected(self):
        """Prevent direct rating requests for inactive items."""

        CatalogItem.objects.filter(
            pk=self.item.pk
        ).update(is_active=False)

        response = self.client.post(
            self.url,
            {"score": "5"},
        )

        self.assertEqual(response.status_code, 404)
        self.assertFalse(CatalogRating.objects.exists())

    def test_unavailable_item_is_rejected(self):
        """Prevent ratings of unavailable services."""

        CatalogItem.objects.filter(
            pk=self.item.pk
        ).update(is_available=False)

        response = self.client.post(
            self.url,
            {"score": "5"},
        )

        self.assertEqual(response.status_code, 404)
        self.assertFalse(CatalogRating.objects.exists())

    def test_hidden_category_hierarchy_is_rejected(self):
        """Enforce visibility across all category ancestors."""

        Category.objects.filter(
            pk=self.parent.pk
        ).update(is_active=False)

        response = self.client.post(
            self.url,
            {"score": "5"},
        )

        self.assertEqual(response.status_code, 404)
        self.assertFalse(CatalogRating.objects.exists())

    def test_unknown_item_is_rejected(self):
        """Return a controlled response for nonexistent items."""

        url = reverse(
            "catalog:submit_rating",
            kwargs={"slug": "nonexistent-service"},
        )

        response = self.client.post(
            url,
            {"score": "5"},
        )

        self.assertEqual(response.status_code, 404)

        self.assertEqual(
            response.json()["code"],
            "item_unavailable",
        )

        self.assertFalse(CatalogRating.objects.exists())

    def test_rating_response_is_not_cacheable(self):
        """Prevent caching of personalized rating responses."""

        response = self.client.post(
            self.url,
            {"score": "5"},
        )

        self.assertEqual(response.status_code, 201)

        cache_control = response["Cache-Control"]

        self.assertIn("no-store", cache_control)
        self.assertIn("private", cache_control)

    def test_database_contention_returns_503(self):
        """Handle temporary synchronization failures safely."""

        with patch(
            "catalog.rating_views.save_catalog_rating",
            side_effect=AccountIdentityBusyError(
                "Simulated database contention."
            ),
        ):

            response = self.client.post(
                self.url,
                {"score": "5"},
            )

        self.assertEqual(response.status_code, 503)

        self.assertEqual(
            response.json()["code"],
            "temporarily_unavailable",
        )

        self.assertFalse(CatalogRating.objects.exists())

    def test_statistics_failure_rolls_back_new_rating(self):
        """Roll back persistence when statistics retrieval fails."""

        with patch(
            "catalog.rating_views.get_rating_summary",
            side_effect=DatabaseError(
                "Simulated database failure."
            ),
        ):

            with self.assertLogs(
                "catalog.rating_views",
                level="ERROR",
            ):

                response = self.client.post(
                    self.url,
                    {"score": "5"},
                )

        self.assertEqual(response.status_code, 500)

        self.assertEqual(
            response.json()["code"],
            "persistence_failed",
        )

        self.assertNotContains(
            response,
            "Simulated database failure.",
            status_code=500,
        )

        self.assertFalse(CatalogRating.objects.exists())

    def test_statistics_failure_rolls_back_rating_update(self):
        """Preserve the previous rating if an update fails."""

        rating = CatalogRating.objects.create(
            user=self.user,
            item=self.item,
            score=3,
        )

        with patch(
            "catalog.rating_views.get_rating_summary",
            side_effect=DatabaseError(
                "Simulated statistics failure."
            ),
        ):

            with self.assertLogs(
                "catalog.rating_views",
                level="ERROR",
            ):

                response = self.client.post(
                    self.url,
                    {"score": "5"},
                )

        self.assertEqual(response.status_code, 500)

        rating.refresh_from_db()

        self.assertEqual(rating.score, 3)
        self.assertEqual(CatalogRating.objects.count(), 1)

    def test_detail_without_ratings(self):
        """Represent unrated services without a zero-star average."""

        url = reverse(
            "catalog:detail",
            kwargs={"slug": self.item.slug},
        )

        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            response.context["rating_summary"],
            {
                "average": None,
                "count": 0,
            },
        )

        self.assertIsNone(
            response.context["user_rating_score"]
        )

    def test_anonymous_detail_shows_public_statistics(self):
        """Expose aggregate statistics without personal data."""

        CatalogRating.objects.create(
            user=self.other_user,
            item=self.item,
            score=4,
        )

        self.client.logout()

        url = reverse(
            "catalog:detail",
            kwargs={"slug": self.item.slug},
        )

        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            response.context["rating_summary"],
            {
                "average": 4.0,
                "count": 1,
            },
        )

        self.assertIsNone(
            response.context["user_rating_score"]
        )

    def test_detail_returns_only_own_rating_score(self):
        """Keep personal ratings isolated between accounts."""

        CatalogRating.objects.create(
            user=self.user,
            item=self.item,
            score=5,
        )

        CatalogRating.objects.create(
            user=self.other_user,
            item=self.item,
            score=2,
        )

        url = reverse(
            "catalog:detail",
            kwargs={"slug": self.item.slug},
        )

        response = self.client.get(
            url,
            {"user_id": self.other_user.pk},
        )

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            response.context["user_rating_score"],
            5,
        )

        self.assertEqual(
            response.context["rating_summary"],
            {
                "average": 3.5,
                "count": 2,
            },
        )

    def test_detail_does_not_assign_another_users_rating(self):
        """Keep an unrated user's personal selection empty."""

        CatalogRating.objects.create(
            user=self.other_user,
            item=self.item,
            score=5,
        )

        url = reverse(
            "catalog:detail",
            kwargs={"slug": self.item.slug},
        )

        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)

        self.assertIsNone(
            response.context["user_rating_score"]
        )

        self.assertEqual(
            response.context["rating_summary"]["count"],
            1,
        )

    def test_personalized_detail_is_not_cacheable(self):
        """Prevent shared caching of personalized service pages."""

        url = reverse(
            "catalog:detail",
            kwargs={"slug": self.item.slug},
        )

        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)

        cache_control = response["Cache-Control"]

        self.assertIn("no-store", cache_control)
        self.assertIn("private", cache_control)

    def test_authenticated_detail_renders_rating_form(self):
        """Render the five permitted rating controls."""

        url = reverse(
            "catalog:detail",
            kwargs={"slug": self.item.slug},
        )

        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)

        self.assertContains(
            response,
            'id="catalog-rating-form"',
        )

        self.assertContains(
            response,
            'name="score"',
            count=5,
        )

        self.assertContains(
            response,
            f'action="{self.url}"',
        )

        self.assertContains(
            response,
            "Submit my rating",
        )

    def test_anonymous_detail_has_no_rating_form(self):
        """Show public statistics without submission controls."""

        self.client.logout()

        url = reverse(
            "catalog:detail",
            kwargs={"slug": self.item.slug},
        )

        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)

        self.assertContains(
            response,
            "Community Ratings",
        )

        self.assertContains(
            response,
            "Sign in to rate",
        )

        self.assertNotContains(
            response,
            'id="catalog-rating-form"',
        )

    def test_existing_rating_is_preselected(self):
        """Restore the current user's saved rating."""

        CatalogRating.objects.create(
            user=self.user,
            item=self.item,
            score=4,
        )

        url = reverse(
            "catalog:detail",
            kwargs={"slug": self.item.slug},
        )

        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)

        self.assertContains(
            response,
            'value="4" checked',
        )

        self.assertContains(
            response,
            "Your saved rating: 4/5",
        )

        self.assertContains(
            response,
            "Update my rating",
        )

    def test_other_users_rating_is_not_preselected(self):
        """Do not restore ratings belonging to another user."""

        CatalogRating.objects.create(
            user=self.other_user,
            item=self.item,
            score=5,
        )

        url = reverse(
            "catalog:detail",
            kwargs={"slug": self.item.slug},
        )

        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)

        self.assertNotContains(
            response,
            'value="5" checked',
        )

        self.assertContains(
            response,
            "You have not rated this service yet.",
        )