
"""
Regression tests for catalogue rating input validation.

Verify permitted scores, malformed submissions,
ambiguous parameters and forged account identifiers.
"""

from django.http import QueryDict
from django.test import SimpleTestCase

from .rating_forms import CatalogRatingForm


class CatalogRatingFormTests(SimpleTestCase):
    """
    Verify rating validation without database access.
    """

    def test_all_permitted_scores_are_valid(self):
        """Accept each of the five permitted scores."""

        for score in range(1, 6):
            with self.subTest(score=score):
                form = CatalogRatingForm(
                    data={"score": str(score)}
                )

                self.assertTrue(form.is_valid())
                self.assertEqual(
                    form.cleaned_data["score"],
                    score,
                )

                self.assertIs(
                    type(form.cleaned_data["score"]),
                    int,
                )

    def test_missing_score_is_rejected(self):
        """Require an explicitly submitted rating."""

        form = CatalogRatingForm(data={})

        self.assertFalse(form.is_valid())
        self.assertIn("score", form.errors)

    def test_empty_score_is_rejected(self):
        """Reject an empty rating selection."""

        form = CatalogRatingForm(
            data={"score": ""}
        )

        self.assertFalse(form.is_valid())
        self.assertIn("score", form.errors)

    def test_out_of_range_scores_are_rejected(self):
        """Reject scores outside the permitted range."""

        for score in ("0", "-1", "6", "100"):
            with self.subTest(score=score):
                form = CatalogRatingForm(
                    data={"score": score}
                )

                self.assertFalse(form.is_valid())
                self.assertIn("score", form.errors)

    def test_malformed_scores_are_rejected(self):
        """Reject values other than the allowed choices."""

        invalid_scores = (
            "abc",
            "True",
            "False",
            "3.5",
            "3.0",
            "1e0",
            "01",
            " 5 ",
        )

        for score in invalid_scores:
            with self.subTest(score=score):
                form = CatalogRatingForm(
                    data={"score": score}
                )

                self.assertFalse(form.is_valid())
                self.assertIn("score", form.errors)

    def test_extreme_input_is_rejected(self):
        """Reject unusually large rating submissions."""

        form = CatalogRatingForm(
            data={"score": "9" * 20000}
        )

        self.assertFalse(form.is_valid())
        self.assertIn("score", form.errors)

    def test_multiple_scores_are_rejected(self):
        """Prevent ambiguous repeated parameters."""

        form = CatalogRatingForm(
            data=QueryDict("score=1&score=5")
        )

        self.assertFalse(form.is_valid())
        self.assertIn("score", form.errors)

    def test_repeated_identical_scores_are_rejected(self):
        """Reject duplicate parameters even if identical."""

        form = CatalogRatingForm(
            data=QueryDict("score=5&score=5")
        )

        self.assertFalse(form.is_valid())
        self.assertIn("score", form.errors)

    def test_single_querydict_score_is_valid(self):
        """Accept a normal HTTP form submission."""

        form = CatalogRatingForm(
            data=QueryDict("score=4")
        )

        self.assertTrue(form.is_valid())
        self.assertEqual(
            form.cleaned_data["score"],
            4,
        )

    def test_forged_identifiers_are_ignored(self):
        """Exclude browser-supplied identity fields."""

        form = CatalogRatingForm(
            data={
                "score": "5",
                "user": "999",
                "user_id": "999",
                "item": "999",
                "item_id": "999",
                "rating_id": "999",
                "role": "admin",
                "is_staff": "true",
                "is_superuser": "true",
            }
        )

        self.assertTrue(form.is_valid())

        self.assertEqual(
            form.cleaned_data,
            {"score": 5},
        )