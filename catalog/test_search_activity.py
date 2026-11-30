
"""
Automated tests for privacy-conscious catalogue
search activity tracking.

Verify account isolation, category visibility,
input validation and failure handling.
"""

from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.db import DatabaseError
from django.test import TestCase
from django.utils import timezone

from .activity import record_search_categories
from .models import CatalogActivity, Category


class SearchActivityTests(TestCase):
    """
    Verify safe persistence of catalogue search interests.
    """

    @classmethod
    def setUpTestData(cls):

        User = get_user_model()

        cls.student = User.objects.create_user(
            username="search_student",
            email="search.student@example.com",
            password="SearchTestPassword123!",
        )

        cls.other_student = User.objects.create_user(
            username="other_search_student",
            email="other.search@example.com",
            password="OtherTestPassword123!",
        )

        cls.inactive_student = User.objects.create_user(
            username="inactive_search_student",
            email="inactive.search@example.com",
            password="InactiveTestPassword123!",
            is_active=False,
        )

        # Create four publicly visible categories.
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

        # An active child of an inactive category must
        # remain excluded from public catalogue activity.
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

    def search_activities(self):
        """
        Return search activity records only.
        """

        return CatalogActivity.objects.filter(
            activity_type=CatalogActivity.ActivityType.SEARCH,
        )

    def test_records_valid_search_categories(self):

        record_search_categories(
            user=self.student,
            category_ids=[
                self.interviews.pk,
                self.advising.pk,
            ],
        )

        activities = self.search_activities()

        self.assertEqual(activities.count(), 2)

        self.assertSetEqual(
            set(
                activities.values_list(
                    "search_query",
                    flat=True,
                )
            ),
            {
                f"category:{self.interviews.pk}",
                f"category:{self.advising.pk}",
            },
        )

        # Search records contain category tokens only,
        # without an associated catalogue item.
        self.assertFalse(
            activities.filter(
                item__isnull=False,
            ).exists()
        )

        self.assertFalse(
            activities.exclude(
                user=self.student,
            ).exists()
        )

    def test_duplicate_categories_are_deduplicated(self):

        record_search_categories(
            user=self.student,
            category_ids=[
                self.interviews.pk,
                self.interviews.pk,
                self.interviews.pk,
            ],
        )

        self.assertEqual(
            self.search_activities().count(),
            1,
        )

    def test_repeated_search_within_24_hours(self):

        for _ in range(3):

            record_search_categories(
                user=self.student,
                category_ids=[self.interviews.pk],
            )

        self.assertEqual(
            self.search_activities().count(),
            1,
        )

    def test_search_after_24_hours_creates_new_activity(self):

        activity = CatalogActivity.objects.create(
            user=self.student,
            activity_type=CatalogActivity.ActivityType.SEARCH,
            search_query=f"category:{self.interviews.pk}",
        )

        CatalogActivity.objects.filter(
            pk=activity.pk,
        ).update(
            created_at=timezone.now() - timedelta(hours=25),
        )

        record_search_categories(
            user=self.student,
            category_ids=[self.interviews.pk],
        )

        self.assertEqual(
            self.search_activities().count(),
            2,
        )

    def test_search_activity_is_isolated_by_account(self):

        for student in (
            self.student,
            self.other_student,
        ):

            record_search_categories(
                user=student,
                category_ids=[self.interviews.pk],
            )

        self.assertEqual(
            self.search_activities().filter(
                user=self.student,
            ).count(),
            1,
        )

        self.assertEqual(
            self.search_activities().filter(
                user=self.other_student,
            ).count(),
            1,
        )

    def test_anonymous_search_is_not_recorded(self):

        record_search_categories(
            user=AnonymousUser(),
            category_ids=[self.interviews.pk],
        )

        self.assertFalse(
            self.search_activities().exists()
        )

    def test_inactive_account_is_not_tracked(self):

        record_search_categories(
            user=self.inactive_student,
            category_ids=[self.interviews.pk],
        )

        self.assertFalse(
            self.search_activities().exists()
        )

    def test_stale_active_account_is_rechecked(self):

        User = get_user_model()

        User.objects.filter(
            pk=self.student.pk,
        ).update(
            is_active=False,
        )

        # The in-memory user still appears active.
        self.assertTrue(self.student.is_active)

        record_search_categories(
            user=self.student,
            category_ids=[self.interviews.pk],
        )

        self.assertFalse(
            self.search_activities().exists()
        )

    def test_empty_category_list_is_ignored(self):

        record_search_categories(
            user=self.student,
            category_ids=[],
        )

        self.assertFalse(
            self.search_activities().exists()
        )

    def test_excessively_broad_search_is_ignored(self):

        record_search_categories(
            user=self.student,
            category_ids=[
                self.workshops.pk,
                self.interviews.pk,
                self.advising.pk,
                self.events.pk,
            ],
        )

        self.assertFalse(
            self.search_activities().exists()
        )

    def test_invalid_category_identifiers_are_rejected(self):

        invalid_values = (
            True,
            False,
            0,
            -1,
            "1",
            "salary negotiation",
            None,
            1.5,
        )

        for value in invalid_values:

            with self.subTest(value=value):

                record_search_categories(
                    user=self.student,
                    category_ids=[value],
                )

                self.assertFalse(
                    self.search_activities().exists()
                )

    def test_hidden_categories_are_rejected(self):

        for category in (
            self.hidden_parent,
            self.hidden_child,
        ):

            with self.subTest(category=category.slug):

                record_search_categories(
                    user=self.student,
                    category_ids=[
                        self.interviews.pk,
                        category.pk,
                    ],
                )

                self.assertFalse(
                    self.search_activities().exists()
                )

    def test_nonexistent_category_is_rejected(self):

        record_search_categories(
            user=self.student,
            category_ids=[999999],
        )

        self.assertFalse(
            self.search_activities().exists()
        )

    def test_database_failure_does_not_interrupt_browsing(self):

        with patch(
            "catalog.activity.CatalogActivity.objects.bulk_create",
            side_effect=DatabaseError(
                "Simulated database failure"
            ),
        ):

            with self.assertLogs(
                "catalog.activity",
                level="ERROR",
            ) as captured_logs:

                record_search_categories(
                    user=self.student,
                    category_ids=[self.interviews.pk],
                )

        self.assertIn(
            "Unable to record catalogue search interests.",
            "\n".join(captured_logs.output),
        )

        self.assertFalse(
            self.search_activities().exists()
        )

    def test_legacy_search_text_does_not_block_category_interest(self):

        CatalogActivity.objects.create(
            user=self.student,
            activity_type=CatalogActivity.ActivityType.SEARCH,
            search_query="interview preparation",
        )

        record_search_categories(
            user=self.student,
            category_ids=[self.interviews.pk],
        )

        self.assertEqual(
            self.search_activities().count(),
            2,
        )

        self.assertTrue(
            self.search_activities().filter(
                search_query=f"category:{self.interviews.pk}",
            ).exists()
        )