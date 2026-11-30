
"""
Regression tests for TaskFlow business analytics.

Verify statistical accuracy, category hierarchies,
reporting boundaries, monetary calculations, privacy
and JSON-compatible output using isolated test data.
"""

import json

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from .activity import SEARCH_CATEGORY_PREFIX
from .analytics_services import get_analytics_data
from .models import (
    CatalogActivity,
    CatalogItem,
    CatalogRating,
    Category,
    Order,
    OrderItem,
)


class AnalyticsServiceTests(TestCase):
    """
    Verify business analytics using deterministic
    catalogue, order, activity and rating fixtures.
    """

    START = date(2026, 11, 10)
    END = date(2026, 11, 12)
    TODAY = date(2026, 11, 30)

    REPORTING_TIMEZONE = ZoneInfo("Europe/Athens")

    @classmethod
    def timestamp(cls, day, hour=12, minute=0):
        """Construct a timezone-aware fixture timestamp."""

        return datetime.combine(
            date(2026, 11, day),
            time(hour, minute),
            tzinfo=cls.REPORTING_TIMEZONE,
        )

    @classmethod
    def setUpTestData(cls):
        """Populate the isolated Django test database."""

        User = get_user_model()

        cls.student_a = User.objects.create_user(
            username="analytics_student_a",
            email="analytics-a@example.com",
        )

        cls.student_b = User.objects.create_user(
            username="analytics_student_b",
            email="analytics-b@example.com",
        )

        # ==============================================
        # CATEGORY HIERARCHY
        # ==============================================

        cls.parent = Category.objects.create(
            name="Career Workshops",
            slug="career-workshops",
        )

        cls.child = Category.objects.create(
            name="Application Preparation",
            slug="application-preparation",
            parent=cls.parent,
        )

        cls.grandchild = Category.objects.create(
            name="Advanced Applications",
            slug="advanced-applications",
            parent=cls.child,
        )

        cls.other = Category.objects.create(
            name="Employer Events",
            slug="employer-events",
        )

        cls.inactive = Category.objects.create(
            name="Archived Workshops",
            slug="archived-workshops",
            parent=cls.parent,
            is_active=False,
        )

        # ==============================================
        # CATALOGUE SERVICES
        # ==============================================

        def create_item(
            name,
            slug,
            category,
            price,
            day=11,
            available=True,
        ):

            item = CatalogItem.objects.create(
                name=name,
                slug=slug,
                description="Analytics test service.",
                category=category,
                image="catalog/items/test.jpg",
                price=Decimal(price),
                is_active=True,
                is_available=available,
            )

            CatalogItem.objects.filter(
                pk=item.pk
            ).update(
                created_at=cls.timestamp(day)
            )

            return item

        cls.item_a = create_item(
            "CV Workshop",
            "cv-workshop",
            cls.child,
            "25.00",
        )

        cls.item_b = create_item(
            "Advanced CV Workshop",
            "advanced-cv-workshop",
            cls.grandchild,
            "0.00",
        )

        cls.item_c = create_item(
            "Employer Networking",
            "employer-networking",
            cls.other,
            "20.00",
            day=9,
        )

        cls.hidden_item = create_item(
            "Archived Workshop",
            "archived-workshop",
            cls.inactive,
            "0.00",
        )

        cls.unavailable_item = create_item(
            "Unavailable Workshop",
            "unavailable-workshop",
            cls.child,
            "15.00",
            available=False,
        )

        # ==============================================
        # HISTORICAL ORDERS
        # ==============================================

        def create_order(user, status, timestamp, lines):

            total = sum(
                (
                    Decimal(price) * quantity
                    for item, quantity, price in lines
                ),
                Decimal("0.00"),
            )

            order = Order.objects.create(
                user=user,
                status=status,
                total_amount=total,
            )

            Order.objects.filter(pk=order.pk).update(
                created_at=timestamp,
            )

            for item, quantity, price in lines:

                OrderItem.objects.create(
                    order=order,
                    catalog_item=item,
                    item_name=item.name,
                    quantity=quantity,
                    unit_price=Decimal(price),
                )

            return order

        # Mixed-category order at the first valid instant.
        cls.mixed_order = create_order(
            cls.student_a,
            Order.OrderStatus.PLACED,
            cls.timestamp(10, 0, 0),
            [
                (cls.item_a, 2, "10.15"),
                (cls.item_b, 1, "0.10"),
                (cls.item_c, 1, "20.00"),
            ],
        )

        # Confirmed order near the end of the last day.
        cls.confirmed_order = create_order(
            cls.student_b,
            Order.OrderStatus.CONFIRMED,
            cls.timestamp(12, 23, 59),
            [
                (cls.item_a, 3, "0.10"),
            ],
        )

        cls.cancelled_order = create_order(
            cls.student_a,
            Order.OrderStatus.CANCELLED,
            cls.timestamp(11),
            [
                (cls.item_a, 1, "99.00"),
            ],
        )

        # Both orders fall outside the reporting period.
        create_order(
            cls.student_a,
            Order.OrderStatus.PLACED,
            cls.timestamp(9, 23, 59),
            [
                (cls.item_a, 1, "7.00"),
            ],
        )

        create_order(
            cls.student_b,
            Order.OrderStatus.PLACED,
            cls.timestamp(13, 0, 0),
            [
                (cls.item_a, 1, "8.00"),
            ],
        )

        # ==============================================
        # CATALOGUE ENGAGEMENT
        # ==============================================

        def create_activity(
            user,
            activity_type,
            day,
            item=None,
            search_query="",
        ):

            activity = CatalogActivity.objects.create(
                user=user,
                activity_type=activity_type,
                item=item,
                search_query=search_query,
            )

            CatalogActivity.objects.filter(
                pk=activity.pk
            ).update(
                created_at=cls.timestamp(day)
            )

            return activity

        view_type = CatalogActivity.ActivityType.VIEW
        search_type = CatalogActivity.ActivityType.SEARCH

        # Two visits by the same account.
        create_activity(
            cls.student_a,
            view_type,
            10,
            item=cls.item_a,
        )

        create_activity(
            cls.student_a,
            view_type,
            10,
            item=cls.item_a,
        )

        create_activity(
            cls.student_b,
            view_type,
            12,
            item=cls.item_c,
        )

        # Valid category search signals.
        for user, category, day in (
            (cls.student_a, cls.child, 11),
            (cls.student_a, cls.parent, 11),
            (cls.student_b, cls.other, 12),
        ):

            create_activity(
                user,
                search_type,
                day,
                search_query=(
                    f"{SEARCH_CATEGORY_PREFIX}{category.pk}"
                ),
            )

        # Legacy raw search text must not be reported.
        create_activity(
            cls.student_a,
            search_type,
            11,
            search_query="Private search text",
        )

        # A malformed search token linked to an item.
        create_activity(
            cls.student_a,
            search_type,
            11,
            item=cls.item_a,
            search_query=(
                f"{SEARCH_CATEGORY_PREFIX}{cls.child.pk}"
            ),
        )

        # A view whose original item no longer exists.
        create_activity(
            cls.student_a,
            view_type,
            11,
        )

        # Activity outside the reporting period.
        create_activity(
            cls.student_b,
            view_type,
            13,
            item=cls.item_a,
        )

        # ==============================================
        # RATINGS
        # ==============================================

        def create_rating(user, item, score, day):

            rating = CatalogRating.objects.create(
                user=user,
                item=item,
                score=score,
                review="Private test review",
            )

            CatalogRating.objects.filter(
                pk=rating.pk
            ).update(
                created_at=cls.timestamp(8),
                updated_at=cls.timestamp(day),
            )

            return rating

        create_rating(
            cls.student_a,
            cls.item_a,
            5,
            10,
        )

        create_rating(
            cls.student_b,
            cls.item_a,
            3,
            11,
        )

        create_rating(
            cls.student_a,
            cls.item_c,
            4,
            12,
        )

        # Rating last updated outside the reporting period.
        create_rating(
            cls.student_b,
            cls.item_b,
            1,
            9,
        )

    def setUp(self):
        """Keep date-sensitive tests deterministic."""

        self.enterContext(
            timezone.override(
                self.REPORTING_TIMEZONE
            )
        )

        self.enterContext(
            patch(
                "catalog.analytics_services.timezone.localdate",
                return_value=self.TODAY,
            )
        )

    def report(self, category="", **overrides):
        """Generate a report using valid default filters."""

        filters = {
            "start_date": self.START,
            "end_date": self.END,
            "category": category,
        }

        filters.update(overrides)

        return get_analytics_data(**filters)

    # ==================================================
    # CATALOGUE ACCURACY
    # ==================================================

    def test_current_catalogue_inventory(self):

        catalogue = self.report()["catalogue"]

        self.assertEqual(catalogue["total_items"], 5)
        self.assertEqual(catalogue["available_items"], 3)
        self.assertEqual(catalogue["free_items"], 2)
        self.assertEqual(catalogue["paid_items"], 3)
        self.assertEqual(catalogue["new_items"], 4)

    def test_parent_category_distribution(self):

        distribution = self.report()[
            "catalogue"
        ]["category_distribution"]

        self.assertEqual(
            {
                row["label"]: row["count"]
                for row in distribution
            },
            {
                "Career Workshops": 4,
                "Employer Events": 1,
            },
        )

    def test_parent_filter_includes_all_descendants(self):

        catalogue = self.report(
            self.parent.slug
        )["catalogue"]

        self.assertEqual(catalogue["total_items"], 4)
        self.assertEqual(catalogue["available_items"], 2)

    def test_subcategory_filter_includes_nested_children(self):

        catalogue = self.report(
            self.child.slug
        )["catalogue"]

        self.assertEqual(catalogue["total_items"], 3)
        self.assertEqual(catalogue["available_items"], 2)

    def test_inactive_category_remains_reportable(self):

        catalogue = self.report(
            self.inactive.slug
        )["catalogue"]

        self.assertEqual(catalogue["total_items"], 1)
        self.assertEqual(catalogue["available_items"], 0)

    def test_inventory_is_independent_of_reporting_dates(self):

        catalogue = self.report(
            start_date=date(2025, 1, 1),
            end_date=date(2025, 1, 3),
        )["catalogue"]

        self.assertEqual(catalogue["total_items"], 5)
        self.assertEqual(catalogue["new_items"], 0)

    # ==================================================
    # ORDER ACCURACY
    # ==================================================

    def test_distinct_order_counts_and_statuses(self):

        orders = self.report()["orders"]

        self.assertEqual(orders["total_orders"], 3)
        self.assertEqual(orders["placed_orders"], 1)
        self.assertEqual(orders["confirmed_orders"], 1)
        self.assertEqual(orders["cancelled_orders"], 1)
        self.assertEqual(orders["active_orders"], 2)

    def test_historical_prices_and_cancelled_order_exclusion(self):

        orders = self.report()["orders"]

        self.assertEqual(orders["ordered_units"], 7)

        self.assertEqual(
            orders["simulated_order_value"],
            "40.70",
        )

    def test_mixed_category_order_value_is_not_overcounted(self):

        workshops = self.report(
            self.parent.slug
        )["orders"]

        employers = self.report(
            self.other.slug
        )["orders"]

        self.assertEqual(workshops["total_orders"], 3)
        self.assertEqual(workshops["active_orders"], 2)
        self.assertEqual(workshops["ordered_units"], 6)

        self.assertEqual(
            workshops["simulated_order_value"],
            "20.70",
        )

        self.assertEqual(employers["total_orders"], 1)
        self.assertEqual(employers["ordered_units"], 1)

        self.assertEqual(
            employers["simulated_order_value"],
            "20.00",
        )

    def test_daily_orders_respect_local_date_boundaries(self):

        daily_orders = self.report()[
            "orders"
        ]["daily_orders"]

        self.assertEqual(
            daily_orders,
            [
                {"date": "2026-11-10", "count": 1},
                {"date": "2026-11-11", "count": 0},
                {"date": "2026-11-12", "count": 1},
            ],
        )

    # ==================================================
    # ENGAGEMENT ACCURACY
    # ==================================================

    def test_engagement_counts_and_distinct_accounts(self):

        engagement = self.report()["engagement"]

        self.assertEqual(engagement["item_views"], 3)
        self.assertEqual(engagement["search_signals"], 3)
        self.assertEqual(engagement["total_interactions"], 6)
        self.assertEqual(engagement["engaged_accounts"], 2)

    def test_engagement_respects_category_scope(self):

        engagement = self.report(
            self.child.slug
        )["engagement"]

        self.assertEqual(engagement["item_views"], 2)
        self.assertEqual(engagement["search_signals"], 1)
        self.assertEqual(engagement["total_interactions"], 3)
        self.assertEqual(engagement["engaged_accounts"], 1)

    def test_daily_engagement_counts(self):

        daily_engagement = self.report()[
            "engagement"
        ]["daily_engagement"]

        self.assertEqual(
            daily_engagement,
            [
                {"date": "2026-11-10", "count": 2},
                {"date": "2026-11-11", "count": 2},
                {"date": "2026-11-12", "count": 2},
            ],
        )

    def test_popular_services_are_ranked_by_views(self):

        popular_services = self.report()[
            "engagement"
        ]["popular_services"]

        self.assertEqual(
            popular_services,
            [
                {
                    "item_id": self.item_a.pk,
                    "label": self.item_a.name,
                    "count": 2,
                },
                {
                    "item_id": self.item_c.pk,
                    "label": self.item_c.name,
                    "count": 1,
                },
            ],
        )

    # ==================================================
    # RATING ACCURACY
    # ==================================================

    def test_rating_average_and_distribution(self):

        ratings = self.report()["ratings"]

        self.assertEqual(ratings["total_ratings"], 3)
        self.assertEqual(ratings["average_rating"], 4.0)
        self.assertEqual(ratings["positive_ratings"], 2)
        self.assertEqual(ratings["positive_percentage"], 66.7)

        self.assertEqual(
            ratings["rating_distribution"],
            [
                {"score": 1, "count": 0},
                {"score": 2, "count": 0},
                {"score": 3, "count": 1},
                {"score": 4, "count": 1},
                {"score": 5, "count": 1},
            ],
        )

    def test_rating_statistics_respect_category_scope(self):

        ratings = self.report(
            self.child.slug
        )["ratings"]

        self.assertEqual(ratings["total_ratings"], 2)
        self.assertEqual(ratings["average_rating"], 4.0)
        self.assertEqual(ratings["positive_percentage"], 50.0)

    # ==================================================
    # EMPTY REPORTING PERIODS
    # ==================================================

    def test_empty_reporting_period_returns_safe_defaults(self):

        data = self.report(
            start_date=date(2025, 1, 1),
            end_date=date(2025, 1, 3),
        )

        self.assertEqual(
            data["orders"]["total_orders"], 0
        )

        self.assertEqual(
            data["orders"]["simulated_order_value"],
            "0.00",
        )

        self.assertEqual(
            data["engagement"]["total_interactions"], 0
        )

        self.assertEqual(
            data["ratings"]["total_ratings"], 0
        )

        self.assertIsNone(
            data["ratings"]["average_rating"]
        )

        self.assertIsNone(
            data["ratings"]["positive_percentage"]
        )

        for series in (
            data["orders"]["daily_orders"],
            data["engagement"]["daily_engagement"],
        ):

            self.assertEqual(len(series), 3)

            self.assertTrue(
                all(row["count"] == 0 for row in series)
            )

    # ==================================================
    # PRIVACY AND JSON SERIALIZATION
    # ==================================================

    def test_report_is_json_serializable_and_private(self):

        data = self.report()

        serialized = json.dumps(data)

        self.assertEqual(json.loads(serialized), data)

        for private_value in (
            self.student_a.username,
            self.student_b.username,
            self.student_a.email,
            self.student_b.email,
            "Private search text",
            "Private test review",
        ):

            self.assertNotIn(
                private_value,
                serialized,
            )

    # ==================================================
    # SERVICE-LEVEL VALIDATION
    # ==================================================

    def test_invalid_date_types_are_rejected(self):

        with self.assertRaises(ValidationError):

            self.report(
                start_date="2026-11-10"
            )

    def test_unknown_category_is_rejected(self):

        with self.assertRaises(ValidationError):

            self.report(
                category="missing-category"
            )

    def test_invalid_reporting_ranges_are_rejected(self):

        invalid_ranges = [
            (self.END, self.START),
            (
                self.START,
                self.TODAY + timedelta(days=1),
            ),
            (
                self.TODAY - timedelta(days=366),
                self.TODAY,
            ),
        ]

        for start_date, end_date in invalid_ranges:

            with self.subTest(
                start_date=start_date,
                end_date=end_date,
            ):

                with self.assertRaises(ValidationError):

                    self.report(
                        start_date=start_date,
                        end_date=end_date,
                    )

    def test_reporting_does_not_modify_source_records(self):

        models = (
            Category,
            CatalogItem,
            Order,
            OrderItem,
            CatalogActivity,
            CatalogRating,
        )

        before = {
            model.__name__: list(
                model.objects.order_by("pk").values()
            )
            for model in models
        }

        self.report()
        self.report(self.parent.slug)

        after = {
            model.__name__: list(
                model.objects.order_by("pk").values()
            )
            for model in models
        }

        self.assertEqual(before, after)