
"""
Regression tests for personalized catalogue activity.

Verify authenticated ownership, visibility restrictions
and safe handling of activity persistence failures.
"""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import IntegrityError
from django.test import TestCase
from django.urls import reverse

from .models import (
    CatalogActivity,
    CatalogItem,
    Category,
)


class CatalogActivityTrackingTests(TestCase):
    """
    Verify that successful catalogue visits produce
    correctly scoped activity records.
    """

    def setUp(self):
        User = get_user_model()

        self.user = User.objects.create_user(
            username="activity_student"
        )

        self.other_user = User.objects.create_user(
            username="other_activity_student"
        )

        self.category = Category.objects.create(
            name="Career Workshops",
            slug="activity-career-workshops",
        )

        self.item = CatalogItem.objects.create(
            name="CV Writing Workshop",
            slug="activity-cv-writing-workshop",
            description="Professional CV development.",
            category=self.category,
            image="catalog/items/test-image.png",
        )

        self.detail_url = reverse(
            "catalog:detail",
            kwargs={"slug": self.item.slug},
        )

    def test_authenticated_item_view_is_recorded(self):
        self.client.force_login(self.user)

        response = self.client.get(self.detail_url)

        self.assertEqual(response.status_code, 200)

        activity = CatalogActivity.objects.get()

        self.assertEqual(activity.user_id, self.user.pk)
        self.assertEqual(activity.item_id, self.item.pk)

        self.assertEqual(
            activity.activity_type,
            CatalogActivity.ActivityType.VIEW
        )

    def test_anonymous_item_view_is_not_recorded(self):
        response = self.client.get(self.detail_url)

        self.assertEqual(response.status_code, 200)
        self.assertFalse(CatalogActivity.objects.exists())

    def test_head_request_is_not_recorded(self):
        self.client.force_login(self.user)

        response = self.client.head(self.detail_url)

        self.assertEqual(response.status_code, 200)
        self.assertFalse(CatalogActivity.objects.exists())

    def test_repeated_visits_are_recorded(self):
        self.client.force_login(self.user)

        self.client.get(self.detail_url)
        self.client.get(self.detail_url)

        self.assertEqual(
            CatalogActivity.objects.filter(
                user=self.user,
                item=self.item,
            ).count(),
            2
        )

    def test_forged_account_identity_is_ignored(self):
        self.client.force_login(self.user)

        response = self.client.get(
            self.detail_url,
            {
                "user_id": self.other_user.pk,
                "username": self.other_user.username,
            }
        )

        self.assertEqual(response.status_code, 200)

        activity = CatalogActivity.objects.get()

        self.assertEqual(activity.user_id, self.user.pk)

        self.assertFalse(
            CatalogActivity.objects.filter(
                user=self.other_user
            ).exists()
        )

    def test_unavailable_item_view_is_not_recorded(self):
        self.client.force_login(self.user)

        self.item.is_available = False
        self.item.save(update_fields=["is_available"])

        response = self.client.get(self.detail_url)

        self.assertEqual(response.status_code, 404)
        self.assertFalse(CatalogActivity.objects.exists())

    def test_inactive_item_view_is_not_recorded(self):
        self.client.force_login(self.user)

        self.item.is_active = False
        self.item.save(update_fields=["is_active"])

        response = self.client.get(self.detail_url)

        self.assertEqual(response.status_code, 404)
        self.assertFalse(CatalogActivity.objects.exists())

    def test_inactive_category_ancestor_prevents_tracking(self):
        self.client.force_login(self.user)

        parent = Category.objects.create(
            name="Inactive Parent",
            slug="activity-inactive-parent",
            is_active=False,
        )

        self.category.parent = parent
        self.category.save(update_fields=["parent"])

        response = self.client.get(self.detail_url)

        self.assertEqual(response.status_code, 404)
        self.assertFalse(CatalogActivity.objects.exists())

    def test_tracking_failure_does_not_break_catalogue(self):
        self.client.force_login(self.user)

        with patch(
            "catalog.activity.CatalogActivity.objects.create",
            side_effect=IntegrityError(
                "Simulated activity persistence failure."
            ),
        ):

            with self.assertLogs(
                "catalog.activity",
                level="ERROR"
            ):

                response = self.client.get(
                    self.detail_url
                )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(CatalogActivity.objects.exists())