
"""
Regression tests for personalized dashboard data.

Verify account isolation, catalogue visibility,
accurate statistics and recent activity ordering.
"""

from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import PermissionDenied
from django.test import Client, RequestFactory, TestCase
from django.utils import timezone

from catalog.cart import CART_SESSION_KEY
from catalog.models import (
    CartState,
    CatalogActivity,
    CatalogItem,
    CatalogRating,
    Category,
    Order,
)

from .dashboard_services import get_dashboard_data


class DashboardDataTests(TestCase):
    """
    Verify personalized dashboard queries independently
    of the HTML presentation layer.
    """

    def setUp(self):
        User = get_user_model()

        self.user = User.objects.create_user(
            username="dashboard_student"
        )

        self.other_user = User.objects.create_user(
            username="other_dashboard_student"
        )

        self.category = Category.objects.create(
            name="Career Workshops",
            slug="dashboard-workshops",
            is_active=True,
        )

        self.first_item = self.create_item("First Workshop")
        self.second_item = self.create_item("Second Workshop")

        self.factory = RequestFactory()

    def create_item(self, name, **overrides):
        """Create a catalogue service for testing."""

        arguments = {
            "name": name,
            "slug": name.lower().replace(" ", "-"),
            "description": "Career development service.",
            "category": self.category,
            "price": Decimal("0.00"),
            "image": "catalog/items/test-image.png",
            "is_active": True,
            "is_available": True,
        }

        arguments.update(overrides)

        return CatalogItem.objects.create(**arguments)

    def record_view(self, item, user=None, minutes_ago=0):
        """Record a service visit with a controlled timestamp."""

        activity = CatalogActivity.objects.create(
            user=user or self.user,
            item=item,
            activity_type=CatalogActivity.ActivityType.VIEW,
        )

        CatalogActivity.objects.filter(
            pk=activity.pk
        ).update(
            created_at=timezone.now() - timedelta(
                minutes=minutes_ago
            )
        )

        return activity

    def dashboard(
        self,
        user=None,
        cart=None,
        *,
        authoritative_cart=None,
    ):
        """Build dashboard data for a controlled request."""

        request = self.factory.get(
            "/accounts/dashboard/"
        )

        request.user = (
            self.user if user is None else user
        )

        if (
            request.user.is_authenticated
            and request.user.is_active
        ):

            client = Client()
            client.force_login(request.user)

            session = client.session
            session[CART_SESSION_KEY] = cart or {}
            session.save()

            request.session = session

            if authoritative_cart is not None:

                CartState.objects.create(
                    session_id=session.session_key,
                    user=request.user,
                    cart=authoritative_cart,
                    revision=3,
                )

        else:

            # Unauthorized requests must be rejected before
            # any authoritative cart access takes place.
            request.session = {}

        return get_dashboard_data(request)

    def test_empty_dashboard_contains_real_zero_values(self):
        data = self.dashboard()

        self.assertEqual(data["total_orders"], 0)
        self.assertEqual(data["total_viewed_services"], 0)
        self.assertEqual(data["total_ratings"], 0)
        self.assertEqual(data["cart_quantity"], 0)

        self.assertEqual(data["recently_viewed"], [])
        self.assertEqual(data["recent_orders"], [])
        self.assertEqual(data["recent_ratings"], [])

    def test_repeated_views_are_counted_once(self):
        self.record_view(
            self.first_item,
            minutes_ago=20,
        )

        self.record_view(
            self.first_item,
            minutes_ago=10,
        )

        self.record_view(self.first_item)

        data = self.dashboard()

        self.assertEqual(
            data["total_viewed_services"],
            1
        )

        self.assertEqual(
            len(data["recently_viewed"]),
            1
        )

    def test_recent_views_follow_latest_visit_order(self):
        self.record_view(
            self.first_item,
            minutes_ago=30,
        )

        self.record_view(
            self.second_item,
            minutes_ago=15,
        )

        self.record_view(self.first_item)

        data = self.dashboard()

        item_ids = [
            item.pk for item in data["recently_viewed"]
        ]

        self.assertEqual(
            item_ids,
            [self.first_item.pk, self.second_item.pk]
        )

    def test_other_accounts_activity_is_excluded(self):
        self.record_view(self.first_item)

        self.record_view(
            self.second_item,
            user=self.other_user,
        )

        Order.objects.create(user=self.other_user)

        CatalogRating.objects.create(
            user=self.other_user,
            item=self.second_item,
            score=5,
        )

        data = self.dashboard()

        self.assertEqual(
            data["total_viewed_services"],
            1
        )

        self.assertEqual(data["total_orders"], 0)
        self.assertEqual(data["total_ratings"], 0)

        self.assertEqual(
            data["recently_viewed"][0].pk,
            self.first_item.pk
        )

    def test_inactive_and_unavailable_items_are_excluded(self):
        self.record_view(self.first_item)
        self.record_view(self.second_item)

        self.first_item.is_active = False
        self.first_item.save(
            update_fields=["is_active"]
        )

        self.second_item.is_available = False
        self.second_item.save(
            update_fields=["is_available"]
        )

        data = self.dashboard()

        self.assertEqual(
            data["total_viewed_services"],
            0
        )

        self.assertEqual(data["recently_viewed"], [])

    def test_inactive_category_ancestor_excludes_activity(self):
        self.record_view(self.first_item)

        CatalogRating.objects.create(
            user=self.user,
            item=self.first_item,
            score=5,
        )

        parent = Category.objects.create(
            name="Inactive Parent",
            slug="dashboard-inactive-parent",
            is_active=False,
        )

        self.category.parent = parent

        self.category.save(
            update_fields=["parent"]
        )

        data = self.dashboard()

        self.assertEqual(
            data["total_viewed_services"],
            0
        )

        self.assertEqual(data["total_ratings"], 0)
        self.assertEqual(data["recent_ratings"], [])

    def test_recent_view_limit_preserves_total_count(self):
        for index in range(8):
            item = self.create_item(
                f"Additional Workshop {index}"
            )

            self.record_view(item)

        data = self.dashboard()

        self.assertEqual(
            data["total_viewed_services"],
            8
        )

        self.assertEqual(
            len(data["recently_viewed"]),
            6
        )

    def test_order_count_and_recent_order_limit(self):
        orders = [
            Order.objects.create(user=self.user)
            for _ in range(5)
        ]

        Order.objects.create(user=self.other_user)

        data = self.dashboard()

        self.assertEqual(data["total_orders"], 5)

        self.assertEqual(
            len(data["recent_orders"]),
            3
        )

        self.assertEqual(
            data["recent_orders"][0].pk,
            orders[-1].pk
        )

        self.assertTrue(
            all(
                order.user_id == self.user.pk
                for order in data["recent_orders"]
            )
        )

    def test_personal_ratings_are_returned(self):
        rating = CatalogRating.objects.create(
            user=self.user,
            item=self.first_item,
            score=4,
        )

        data = self.dashboard()

        self.assertEqual(data["total_ratings"], 1)

        self.assertEqual(
            data["recent_ratings"][0].pk,
            rating.pk
        )

        self.assertEqual(
            data["recent_ratings"][0].score,
            4
        )

    def test_cart_quantities_are_validated_and_counted(self):
        data = self.dashboard(
            cart={
                str(self.first_item.pk): 2,
                str(self.second_item.pk): 3,
                "invalid": 5,
                "999": True,
                "1000": -1,
                "1001": 11,
            }
        )

        self.assertEqual(
            data["cart_quantity"],
            5
        )

    def test_anonymous_account_is_rejected(self):
        with self.assertRaises(PermissionDenied):

            self.dashboard(
                user=AnonymousUser()
            )

    def test_inactive_account_is_rejected(self):
        self.user.is_active = False

        self.user.save(
            update_fields=["is_active"]
        )

        with self.assertRaises(PermissionDenied):

            self.dashboard()


    def test_authoritative_cart_overrides_legacy_cart(self):

        item_id = str(self.first_item.pk)

        data = self.dashboard(
            cart={item_id: 8},
            authoritative_cart={item_id: 2},
        )

        self.assertEqual(data["cart_quantity"], 2)

        state = CartState.objects.get(user=self.user)

        self.assertEqual(state.cart, {item_id: 2})
        self.assertEqual(state.revision, 3)
        self.assertEqual(state.checkout_attempt, {})

    def test_empty_authoritative_cart_prevents_resurrection(self):

        data = self.dashboard(
            cart={str(self.first_item.pk): 5},
            authoritative_cart={},
        )

        self.assertEqual(data["cart_quantity"], 0)

        state = CartState.objects.get(user=self.user)

        self.assertEqual(state.cart, {})
        self.assertEqual(state.revision, 3)
        self.assertEqual(state.checkout_attempt, {})
