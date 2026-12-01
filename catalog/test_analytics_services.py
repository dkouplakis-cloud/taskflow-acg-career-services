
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

    def test_daily_revenue_respects_reporting_boundaries(self):
        """
        Aggregate historical order values by local date.

        Cancelled orders and orders outside the reporting
        period must not contribute to simulated revenue.
        """

        orders = self.report()["orders"]

        self.assertEqual(
            orders["daily_revenue"],
            [
                {
                    "date": "2026-11-10",
                    "amount": "40.40",
                },
                {
                    "date": "2026-11-11",
                    "amount": "0.00",
                },
                {
                    "date": "2026-11-12",
                    "amount": "0.30",
                },
            ],
        )

        daily_total = sum(
            (
                Decimal(row["amount"])
                for row in orders["daily_revenue"]
            ),
            Decimal("0.00"),
        )

        self.assertEqual(
            daily_total,
            Decimal(orders["simulated_order_value"]),
        )

    def test_daily_revenue_respects_category_scope(self):
        """
        Mixed-category orders must contribute only
        the monetary value of matching order lines.
        """

        workshops = self.report(
            self.parent.slug
        )["orders"]["daily_revenue"]

        employers = self.report(
            self.other.slug
        )["orders"]["daily_revenue"]

        self.assertEqual(
            [row["amount"] for row in workshops],
            ["20.40", "0.00", "0.30"],
        )

        self.assertEqual(
            [row["amount"] for row in employers],
            ["20.00", "0.00", "0.00"],
        )

    def test_best_selling_items_are_ranked_by_units(self):
        """
        Rank services by ordered quantity rather than
        catalogue price or simulated monetary value.
        """

        orders = self.report()["orders"]

        self.assertEqual(
            orders["best_selling_items"],
            [
                {
                    "item_id": self.item_a.pk,
                    "label": self.item_a.name,
                    "count": 5,
                },
                {
                    "item_id": self.item_b.pk,
                    "label": self.item_b.name,
                    "count": 1,
                },
                {
                    "item_id": self.item_c.pk,
                    "label": self.item_c.name,
                    "count": 1,
                },
            ],
        )

    def test_best_selling_items_respect_category_scope(self):
        """Rank only services inside the selected category."""

        workshops = self.report(
            self.parent.slug
        )["orders"]["best_selling_items"]

        employers = self.report(
            self.other.slug
        )["orders"]["best_selling_items"]

        self.assertEqual(
            [
                (row["item_id"], row["count"])
                for row in workshops
            ],
            [
                (self.item_a.pk, 5),
                (self.item_b.pk, 1),
            ],
        )

        self.assertEqual(
            employers,
            [
                {
                    "item_id": self.item_c.pk,
                    "label": self.item_c.name,
                    "count": 1,
                },
            ],
        )

    def test_best_selling_items_limit_and_tie_breaking(self):
        """
        Return at most five services with deterministic
        ordering when ordered quantities are equal.
        """

        order = Order.objects.create(
            user=self.student_a,
            status=Order.OrderStatus.CONFIRMED,
            total_amount=Decimal("10.00"),
        )

        Order.objects.filter(
            pk=order.pk
        ).update(
            created_at=self.timestamp(11)
        )

        additional_items = []

        # Create tied quantities in reverse alphabetical
        # order to verify that ranking is deterministic.
        for index in reversed(range(5)):

            item = CatalogItem.objects.create(
                name=f"Ranking Service {index}",
                slug=f"ranking-service-{index}",
                description="Ranking test service.",
                category=self.child,
                image="catalog/items/test.jpg",
                price=Decimal("1.00"),
                is_active=True,
                is_available=True,
            )

            OrderItem.objects.create(
                order=order,
                catalog_item=item,
                item_name=item.name,
                quantity=2,
                unit_price=Decimal("1.00"),
            )

            additional_items.append(item)

        ranked_items = self.report()[
            "orders"
        ]["best_selling_items"]

        self.assertEqual(len(ranked_items), 5)

        expected_items = sorted(
            additional_items,
            key=lambda item: item.name,
        )[:4]

        self.assertEqual(
            [row["item_id"] for row in ranked_items],
            [self.item_a.pk] + [
                item.pk for item in expected_items
            ],
        )

        self.assertEqual(
            [row["count"] for row in ranked_items],
            [5, 2, 2, 2, 2],
        )

    def test_empty_period_returns_zero_revenue_and_no_rankings(self):
        """Empty reporting periods must return safe defaults."""

        orders = self.report(
            start_date=date(2025, 1, 1),
            end_date=date(2025, 1, 3),
        )["orders"]

        self.assertEqual(
            orders["daily_revenue"],
            [
                {
                    "date": "2025-01-01",
                    "amount": "0.00",
                },
                {
                    "date": "2025-01-02",
                    "amount": "0.00",
                },
                {
                    "date": "2025-01-03",
                    "amount": "0.00",
                },
            ],
        )

        self.assertEqual(
            orders["best_selling_items"],
            [],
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

    def test_most_viewed_categories_are_ranked_correctly(self):
        """
        Aggregate valid item views by category.

        Search signals, missing items and out-of-period
        activity must not contribute to view counts.
        """

        engagement = self.report()["engagement"]

        self.assertEqual(
            engagement["most_viewed_categories"],
            [
                {
                    "category_id": self.child.pk,
                    "label": self.child.name,
                    "count": 2,
                },
                {
                    "category_id": self.other.pk,
                    "label": self.other.name,
                    "count": 1,
                },
            ],
        )

        self.assertEqual(
            sum(
                row["count"]
                for row in engagement[
                    "most_viewed_categories"
                ]
            ),
            engagement["item_views"],
        )

    def test_most_viewed_categories_respect_category_scope(self):
        """
        Category filters must restrict engagement
        statistics to the selected category subtree.
        """

        workshops = self.report(
            self.parent.slug
        )["engagement"]["most_viewed_categories"]

        employers = self.report(
            self.other.slug
        )["engagement"]["most_viewed_categories"]

        self.assertEqual(
            workshops,
            [
                {
                    "category_id": self.child.pk,
                    "label": self.child.name,
                    "count": 2,
                },
            ],
        )

        self.assertEqual(
            employers,
            [
                {
                    "category_id": self.other.pk,
                    "label": self.other.name,
                    "count": 1,
                },
            ],
        )

    def test_most_viewed_categories_include_nested_categories(self):
        """
        Nested categories must remain individually
        reportable without duplicating parent totals.
        """

        activity = CatalogActivity.objects.create(
            user=self.student_a,
            activity_type=CatalogActivity.ActivityType.VIEW,
            item=self.item_b,
        )

        CatalogActivity.objects.filter(
            pk=activity.pk
        ).update(
            created_at=self.timestamp(11),
        )

        engagement = self.report(
            self.parent.slug
        )["engagement"]

        self.assertEqual(
            engagement["most_viewed_categories"],
            [
                {
                    "category_id": self.child.pk,
                    "label": self.child.name,
                    "count": 2,
                },
                {
                    "category_id": self.grandchild.pk,
                    "label": self.grandchild.name,
                    "count": 1,
                },
            ],
        )

        self.assertEqual(
            engagement["item_views"],
            3,
        )

        nested_categories = self.report(
            self.grandchild.slug
        )["engagement"]["most_viewed_categories"]

        self.assertEqual(
            nested_categories,
            [
                {
                    "category_id": self.grandchild.pk,
                    "label": self.grandchild.name,
                    "count": 1,
                },
            ],
        )

    def test_most_viewed_categories_empty_reporting_period(self):
        """
        Empty periods must not produce misleading
        category rankings with fabricated view counts.
        """

        engagement = self.report(
            start_date=date(2025, 1, 1),
            end_date=date(2025, 1, 3),
        )["engagement"]

        self.assertEqual(
            engagement["most_viewed_categories"],
            [],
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

    def test_highest_rated_items_are_ranked_correctly(self):
        """
        Rank services by average rating, using rating
        count to resolve equal averages.
        """

        ratings = self.report()["ratings"]

        self.assertEqual(
            ratings["highest_rated_items"],
            [
                {
                    "item_id": self.item_a.pk,
                    "label": self.item_a.name,
                    "average_rating": 4.0,
                    "rating_count": 2,
                },
                {
                    "item_id": self.item_c.pk,
                    "label": self.item_c.name,
                    "average_rating": 4.0,
                    "rating_count": 1,
                },
            ],
        )

    def test_highest_rated_items_respect_category_scope(self):
        """
        Rankings must include only services within
        the selected category and its descendants.
        """

        workshops = self.report(
            self.parent.slug
        )["ratings"]["highest_rated_items"]

        employers = self.report(
            self.other.slug
        )["ratings"]["highest_rated_items"]

        self.assertEqual(
            workshops,
            [
                {
                    "item_id": self.item_a.pk,
                    "label": self.item_a.name,
                    "average_rating": 4.0,
                    "rating_count": 2,
                },
            ],
        )

        self.assertEqual(
            employers,
            [
                {
                    "item_id": self.item_c.pk,
                    "label": self.item_c.name,
                    "average_rating": 4.0,
                    "rating_count": 1,
                },
            ],
        )

    def test_highest_rated_items_limit_and_tie_breaking(self):
        """
        Return at most five services, prioritizing
        average score before rating count or name.
        """

        additional_items = []

        # Six equally rated services exceed the
        # maximum ranking size of five.
        for index in reversed(range(6)):

            item = CatalogItem.objects.create(
                name=f"Rated Service {index}",
                slug=f"rated-service-{index}",
                description="Rating ranking test service.",
                category=self.child,
                image="catalog/items/test.jpg",
                price=Decimal("0.00"),
                is_active=True,
                is_available=True,
            )

            rating = CatalogRating.objects.create(
                user=self.student_a,
                item=item,
                score=5,
            )

            CatalogRating.objects.filter(
                pk=rating.pk
            ).update(
                created_at=self.timestamp(11),
                updated_at=self.timestamp(11),
            )

            additional_items.append(item)

        ranked_items = self.report()[
            "ratings"
        ]["highest_rated_items"]

        expected_items = sorted(
            additional_items,
            key=lambda item: item.name,
        )[:5]

        self.assertEqual(len(ranked_items), 5)

        self.assertEqual(
            [row["item_id"] for row in ranked_items],
            [item.pk for item in expected_items],
        )

        self.assertEqual(
            [
                row["average_rating"]
                for row in ranked_items
            ],
            [5.0] * 5,
        )

        self.assertEqual(
            [
                row["rating_count"]
                for row in ranked_items
            ],
            [1] * 5,
        )

    def test_highest_rated_items_empty_reporting_period(self):
        """
        Periods without ratings must return an empty
        ranking instead of misleading zero-rated items.
        """

        ratings = self.report(
            start_date=date(2025, 1, 1),
            end_date=date(2025, 1, 3),
        )["ratings"]

        self.assertEqual(
            ratings["highest_rated_items"],
            [],
        )

    def test_items_without_views_are_identified(self):
        """
        Identify services with no valid recorded views
        during the selected reporting period.
        """

        statistics = self.report()["underperforming"]

        self.assertEqual(
            statistics["no_view_count"],
            3,
        )

        self.assertEqual(
            statistics["no_view_items"],
            [
                {
                    "item_id": self.item_b.pk,
                    "label": self.item_b.name,
                },
                {
                    "item_id": self.hidden_item.pk,
                    "label": self.hidden_item.name,
                },
                {
                    "item_id": self.unavailable_item.pk,
                    "label": self.unavailable_item.name,
                },
            ],
        )

    def test_items_without_sales_are_identified(self):
        """
        Services with qualifying orders must not appear
        in the list of services without sales.
        """

        statistics = self.report()["underperforming"]

        self.assertEqual(
            statistics["no_sale_count"],
            2,
        )

        self.assertEqual(
            statistics["no_sale_items"],
            [
                {
                    "item_id": self.hidden_item.pk,
                    "label": self.hidden_item.name,
                },
                {
                    "item_id": self.unavailable_item.pk,
                    "label": self.unavailable_item.name,
                },
            ],
        )

    def test_underperforming_items_respect_category_scope(self):
        """
        Performance opportunities must remain restricted
        to the selected category and its descendants.
        """

        statistics = self.report(
            self.child.slug
        )["underperforming"]

        self.assertEqual(
            statistics["no_view_count"],
            2,
        )

        self.assertEqual(
            statistics["no_sale_count"],
            1,
        )

        self.assertEqual(
            [
                row["item_id"]
                for row in statistics["no_view_items"]
            ],
            [
                self.item_b.pk,
                self.unavailable_item.pk,
            ],
        )

        self.assertEqual(
            [
                row["item_id"]
                for row in statistics["no_sale_items"]
            ],
            [
                self.unavailable_item.pk,
            ],
        )

        employers = self.report(
            self.other.slug
        )["underperforming"]

        self.assertEqual(
            employers["no_view_count"],
            0,
        )

        self.assertEqual(
            employers["no_sale_count"],
            0,
        )

    def test_cancelled_orders_and_searches_do_not_count(self):
        """
        Cancelled orders and search signals must not
        incorrectly remove underperforming services.
        """

        OrderItem.objects.create(
            order=self.cancelled_order,
            catalog_item=self.unavailable_item,
            item_name=self.unavailable_item.name,
            quantity=1,
            unit_price=Decimal("15.00"),
        )

        activity = CatalogActivity.objects.create(
            user=self.student_a,
            item=self.unavailable_item,
            activity_type=CatalogActivity.ActivityType.SEARCH,
            search_query=(
                f"{SEARCH_CATEGORY_PREFIX}{self.child.pk}"
            ),
        )

        CatalogActivity.objects.filter(
            pk=activity.pk
        ).update(
            created_at=self.timestamp(11),
        )

        statistics = self.report()["underperforming"]

        self.assertIn(
            self.unavailable_item.pk,
            [
                row["item_id"]
                for row in statistics["no_view_items"]
            ],
        )

        self.assertIn(
            self.unavailable_item.pk,
            [
                row["item_id"]
                for row in statistics["no_sale_items"]
            ],
        )

    def test_items_created_after_period_are_excluded(self):
        """
        Services that did not yet exist must not be
        classified as underperforming.
        """

        statistics = self.report(
            start_date=date(2025, 1, 1),
            end_date=date(2025, 1, 3),
        )["underperforming"]

        self.assertEqual(
            statistics["no_view_count"],
            0,
        )

        self.assertEqual(
            statistics["no_sale_count"],
            0,
        )

        self.assertEqual(
            statistics["no_view_items"],
            [],
        )

        self.assertEqual(
            statistics["no_sale_items"],
            [],
        )

    def test_daily_registrations_respect_date_boundaries(self):
        """
        Account registrations must be grouped by
        local calendar date within the selected period.
        """

        User = get_user_model()

        User.objects.filter(
            pk=self.student_a.pk
        ).update(
            date_joined=self.timestamp(10, 0, 0),
        )

        User.objects.filter(
            pk=self.student_b.pk
        ).update(
            date_joined=self.timestamp(12, 23, 59),
        )

        # Accounts outside either reporting boundary
        # must not contribute to registration totals.
        User.objects.create_user(
            username="registration_before_period",
            date_joined=self.timestamp(9, 23, 59),
        )

        User.objects.create_user(
            username="registration_after_period",
            date_joined=self.timestamp(13, 0, 0),
        )

        registrations = self.report()["registrations"]

        self.assertEqual(
            registrations["total_registrations"],
            2,
        )

        self.assertEqual(
            registrations["daily_registrations"],
            [
                {
                    "date": "2026-11-10",
                    "count": 1,
                },
                {
                    "date": "2026-11-11",
                    "count": 0,
                },
                {
                    "date": "2026-11-12",
                    "count": 1,
                },
            ],
        )

    def test_registrations_include_inactive_accounts(self):
        """
        Deactivation must not remove an existing
        account from registration statistics.
        """

        User = get_user_model()

        User.objects.filter(
            pk=self.student_a.pk
        ).update(
            date_joined=self.timestamp(11),
            is_active=False,
        )

        User.objects.filter(
            pk=self.student_b.pk
        ).update(
            date_joined=self.timestamp(11),
        )

        registrations = self.report()["registrations"]

        self.assertEqual(
            registrations["total_registrations"],
            2,
        )

        self.assertEqual(
            [
                row["count"]
                for row in registrations[
                    "daily_registrations"
                ]
            ],
            [0, 2, 0],
        )

    def test_registrations_are_category_independent(self):
        """
        Catalogue filters must not alter account
        registration statistics.
        """

        User = get_user_model()

        User.objects.filter(
            pk=self.student_a.pk
        ).update(
            date_joined=self.timestamp(10),
        )

        User.objects.filter(
            pk=self.student_b.pk
        ).update(
            date_joined=self.timestamp(12),
        )

        all_categories = self.report()[
            "registrations"
        ]

        workshops = self.report(
            self.parent.slug
        )["registrations"]

        employers = self.report(
            self.other.slug
        )["registrations"]

        self.assertEqual(
            all_categories["total_registrations"],
            2,
        )

        self.assertEqual(
            workshops,
            all_categories,
        )

        self.assertEqual(
            employers,
            all_categories,
        )

    def test_registrations_empty_reporting_period(self):
        """
        A period without account creations must return
        a continuous series containing zero counts.
        """

        User = get_user_model()

        User.objects.filter(
            pk__in=[
                self.student_a.pk,
                self.student_b.pk,
            ]
        ).update(
            date_joined=self.timestamp(11),
        )

        registrations = self.report(
            start_date=date(2025, 1, 1),
            end_date=date(2025, 1, 3),
        )["registrations"]

        self.assertEqual(
            registrations["total_registrations"],
            0,
        )

        self.assertEqual(
            registrations["daily_registrations"],
            [
                {
                    "date": "2025-01-01",
                    "count": 0,
                },
                {
                    "date": "2025-01-02",
                    "count": 0,
                },
                {
                    "date": "2025-01-03",
                    "count": 0,
                },
            ],
        )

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