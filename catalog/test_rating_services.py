
"""
Regression tests for transactional catalogue ratings.

Verify ownership, session authorization, visibility,
rating updates and database rollback behaviour.
"""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import (
    PermissionDenied,
    ValidationError,
)
from django.db import IntegrityError
from django.test import TestCase

from core.models import UserProfile

from .models import (
    Category,
    CatalogItem,
    CatalogRating,
)
from .rating_forms import CatalogRatingForm
from .rating_services import (
    RatingItemUnavailableError,
    save_catalog_rating,
)


class CatalogRatingServiceTests(TestCase):
    """
    Verify secure creation and modification of ratings.
    """

    @classmethod
    def setUpTestData(cls):
        """Create isolated accounts and catalogue items."""

        User = get_user_model()

        cls.user = User.objects.create_user(
            username="rating_student"
        )

        cls.other_user = User.objects.create_user(
            username="other_rating_student"
        )

        cls.generation = (
            UserProfile.objects.get(
                user=cls.user
            ).session_generation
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

        cls.other_item = CatalogItem.objects.create(
            name="Interview Preparation",
            slug="interview-preparation",
            description="Develop interview skills.",
            category=cls.category,
            image="catalog/items/test-interview.jpg",
            is_active=True,
            is_available=True,
        )

    def submit_rating(self, score="5", **overrides):
        """
        Submit a rating with valid default parameters.

        Individual tests may override these parameters
        to exercise security and validation boundaries.
        """

        parameters = {
            "actor": self.user,
            "session_generation": self.generation,
            "slug": self.item.slug,
            "form": CatalogRatingForm(
                data={"score": score}
            ),
        }

        parameters.update(overrides)

        return save_catalog_rating(**parameters)

    def test_create_rating(self):
        """Persist a valid rating for the correct owner."""

        rating, created = self.submit_rating("5")

        self.assertTrue(created)
        self.assertEqual(rating.user_id, self.user.pk)
        self.assertEqual(rating.item_id, self.item.pk)
        self.assertEqual(rating.score, 5)
        self.assertEqual(CatalogRating.objects.count(), 1)

    def test_update_existing_rating(self):
        """Modify the existing record without duplication."""

        original, _ = self.submit_rating("3")

        updated, created = self.submit_rating("5")

        self.assertFalse(created)
        self.assertEqual(updated.pk, original.pk)
        self.assertEqual(updated.score, 5)
        self.assertEqual(CatalogRating.objects.count(), 1)

    def test_repeated_rating_does_not_duplicate(self):
        """Repeated submissions retain one rating record."""

        original, _ = self.submit_rating("4")

        repeated, created = self.submit_rating("4")

        self.assertFalse(created)
        self.assertEqual(repeated.pk, original.pk)
        self.assertEqual(CatalogRating.objects.count(), 1)

    def test_existing_written_review_is_preserved(self):
        """Updating the score must not erase a review."""

        original = CatalogRating.objects.create(
            user=self.user,
            item=self.item,
            score=3,
            review="A useful career workshop.",
        )

        updated, _ = self.submit_rating("5")

        updated.refresh_from_db()

        self.assertEqual(updated.pk, original.pk)
        self.assertEqual(updated.score, 5)
        self.assertEqual(
            updated.review,
            "A useful career workshop.",
        )

    def test_other_users_rating_is_not_modified(self):
        """Preserve another account's rating."""

        other_rating = CatalogRating.objects.create(
            user=self.other_user,
            item=self.item,
            score=2,
        )

        rating, created = self.submit_rating("5")

        other_rating.refresh_from_db()

        self.assertTrue(created)
        self.assertEqual(rating.user_id, self.user.pk)
        self.assertEqual(other_rating.score, 2)
        self.assertEqual(CatalogRating.objects.count(), 2)

    def test_other_items_rating_is_not_modified(self):
        """Restrict the update to the requested service."""

        other_rating = CatalogRating.objects.create(
            user=self.user,
            item=self.other_item,
            score=2,
        )

        rating, created = self.submit_rating("5")

        other_rating.refresh_from_db()

        self.assertTrue(created)
        self.assertEqual(rating.item_id, self.item.pk)
        self.assertEqual(other_rating.score, 2)
        self.assertEqual(CatalogRating.objects.count(), 2)

    def test_invalid_form_is_rejected(self):
        """Prevent invalid input from reaching persistence."""

        with self.assertRaises(ValidationError):
            self.submit_rating("6")

        self.assertFalse(CatalogRating.objects.exists())

    def test_anonymous_account_is_rejected(self):
        """Require an authenticated rating owner."""

        with self.assertRaises(PermissionDenied):
            self.submit_rating(
                actor=AnonymousUser()
            )

        self.assertFalse(CatalogRating.objects.exists())

    def test_inactive_account_is_rejected(self):
        """Check account status using fresh database data."""

        User = get_user_model()

        User.objects.filter(
            pk=self.user.pk
        ).update(is_active=False)

        # The in-memory actor still contains its previous
        # state, reproducing a stale authorization object.
        with self.assertRaises(PermissionDenied):
            self.submit_rating()

        self.assertFalse(CatalogRating.objects.exists())

    def test_revoked_session_is_rejected(self):
        """Reject a session issued before revocation."""

        UserProfile.objects.filter(
            user=self.user
        ).update(
            session_generation=self.generation + 1
        )

        with self.assertRaises(PermissionDenied):
            self.submit_rating()

        self.assertFalse(CatalogRating.objects.exists())

    def test_malformed_session_generations_are_rejected(self):
        """Reject missing and incorrectly typed generations."""

        invalid_generations = (
            None,
            True,
            False,
            "1",
            1.0,
            0,
            -1,
        )

        for generation in invalid_generations:
            with self.subTest(generation=generation):

                with self.assertRaises(PermissionDenied):
                    self.submit_rating(
                        session_generation=generation
                    )

        self.assertFalse(CatalogRating.objects.exists())

    def test_inactive_item_is_rejected(self):
        """Prevent ratings of inactive services."""

        CatalogItem.objects.filter(
            pk=self.item.pk
        ).update(is_active=False)

        with self.assertRaises(RatingItemUnavailableError):
            self.submit_rating()

        self.assertFalse(CatalogRating.objects.exists())

    def test_unavailable_item_is_rejected(self):
        """Prevent ratings of unavailable services."""

        CatalogItem.objects.filter(
            pk=self.item.pk
        ).update(is_available=False)

        with self.assertRaises(RatingItemUnavailableError):
            self.submit_rating()

        self.assertFalse(CatalogRating.objects.exists())

    def test_inactive_category_hierarchy_is_rejected(self):
        """Reject services hidden by a category ancestor."""

        Category.objects.filter(
            pk=self.parent.pk
        ).update(is_active=False)

        with self.assertRaises(RatingItemUnavailableError):
            self.submit_rating()

        self.assertFalse(CatalogRating.objects.exists())

    def test_unknown_item_is_rejected(self):
        """Handle nonexistent catalogue services safely."""

        with self.assertRaises(RatingItemUnavailableError):
            self.submit_rating(
                slug="nonexistent-service"
            )

        self.assertFalse(CatalogRating.objects.exists())

    def test_database_failure_rolls_back_rating(self):
        """Prevent partially persisted rating operations."""

        def failing_persistence(*args, **kwargs):

            CatalogRating.objects.create(
                user=self.user,
                item=self.item,
                score=5,
            )

            # Simulate a database failure after a write.
            raise IntegrityError(
                "Simulated rating persistence failure."
            )

        with patch(
            "catalog.rating_services."
            "CatalogRating.objects.update_or_create",
            side_effect=failing_persistence,
        ):

            with self.assertRaises(IntegrityError):
                self.submit_rating()

        self.assertFalse(CatalogRating.objects.exists())