"""
Concurrent checkout transaction regression.

Exercise simultaneous checkout processing using independent
database connections against Django's isolated test database.
"""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from decimal import Decimal
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import connections
from django.test import TransactionTestCase

from .cart import CART_SESSION_KEY
from .checkout_attempt import issue_checkout_attempt
from .checkout_service import (
    CheckoutError,
    _persist_order,
    get_checkout_quote,
)
from .checkout_transaction import complete_checkout
from .models import Category, CatalogItem, Order, OrderItem


class CheckoutConcurrencyTests(TransactionTestCase):

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="concurrent_checkout_student",
        )

        self.category = Category.objects.create(
            name="Concurrent Checkout Services",
            slug="concurrent-checkout-services",
            is_active=True,
        )

        self.service = CatalogItem.objects.create(
            name="Concurrent Checkout Test Service",
            slug="concurrent-checkout-test-service",
            description="Concurrent transaction fixture.",
            category=self.category,
            image="catalog/items/concurrency-test.jpg",
            price=Decimal("15.00"),
            delivery_format=CatalogItem.DeliveryFormat.ONLINE,
            is_active=True,
            is_available=True,
        )

        self.item_id = str(self.service.pk)

    def test_simultaneous_checkout_reference_creates_one_order(self):

        cart = {
            self.item_id: 2,
        }

        request = SimpleNamespace(
            user=self.user,
            session={
                CART_SESSION_KEY: cart.copy(),
            },
        )

        attempt = issue_checkout_attempt(
            request,
            get_checkout_quote(cart),
        )

        reference = str(attempt.reference)

        session_snapshot = deepcopy(request.session)

        # Both independent transactions must reach the
        # persistence boundary before either proceeds.
        persistence_barrier = Barrier(
            2,
            timeout=10,
        )

        def synchronized_persistence(*args, **kwargs):

            persistence_barrier.wait()

            return _persist_order(
                *args,
                **kwargs,
            )

        def checkout_worker():

            try:

                worker_user = (
                    get_user_model()
                    .objects.get(pk=self.user.pk)
                )

                worker_request = SimpleNamespace(
                    user=worker_user,
                    session=deepcopy(session_snapshot),
                )

                try:

                    order, created = complete_checkout(
                        worker_request,
                        reference,
                        payment_method="cash",
                        delivery_methods={
                            self.item_id: "online",
                        },
                    )

                    return {
                        "status": "created" if created else "existing",
                        "order_id": order.pk,
                    }

                except CheckoutError as error:

                    # Only controlled database contention
                    # is acceptable during this test.
                    if "temporarily busy" not in str(error):
                        raise

                    return {
                        "status": "busy",
                        "order_id": None,
                    }

            finally:

                # Close this worker's independent connection.
                connections.close_all()

        with patch(
            "catalog.checkout_transaction._persist_order",
            side_effect=synchronized_persistence,
        ) as persistence:

            with ThreadPoolExecutor(
                max_workers=2
            ) as executor:

                futures = [
                    executor.submit(checkout_worker)
                    for _ in range(2)
                ]

                results = [
                    future.result(timeout=30)
                    for future in futures
                ]

            # Verify that both competing transactions
            # actually reached the persistence boundary.
            self.assertEqual(
                persistence.call_count,
                2,
            )

        statuses = [
            result["status"]
            for result in results
        ]

        self.assertTrue(
            all(
                status in ("created", "existing", "busy")
                for status in statuses
            )
        )

        self.assertLessEqual(
            statuses.count("created"),
            1,
        )

        orders_before_retry = Order.objects.count()

        self.assertLessEqual(
            orders_before_retry,
            1,
        )

        self.assertEqual(
            orders_before_retry,
            statuses.count("created"),
        )

        self.assertEqual(
            OrderItem.objects.count(),
            orders_before_retry,
        )

        # SQLite may reject both overlapping writers.
        # Retry the original authorized checkout attempt.
        retry_request = SimpleNamespace(
            user=self.user,
            session=deepcopy(session_snapshot),
        )

        final_order, created_on_retry = complete_checkout(
            retry_request,
            reference,
            payment_method="cash",
            delivery_methods={
                self.item_id: "online",
            },
        )

        self.assertEqual(
            created_on_retry,
            orders_before_retry == 0,
        )

        # Exactly one complete order must exist.
        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(OrderItem.objects.count(), 1)

        final_order.refresh_from_db()

        self.assertEqual(final_order.user, self.user)

        self.assertEqual(
            str(final_order.checkout_reference),
            reference,
        )

        self.assertEqual(
            final_order.total_amount,
            Decimal("30.00"),
        )

        self.assertEqual(
            final_order.payment_method,
            Order.PaymentMethod.CASH,
        )

        self.assertEqual(
            final_order.payment_status,
            Order.PaymentStatus.PENDING,
        )

        line = final_order.items.get()

        self.assertEqual(line.quantity, 2)
        self.assertEqual(line.unit_price, Decimal("15.00"))
        self.assertEqual(line.delivery_method, "online")

        for result in results:

            if result["order_id"] is not None:

                self.assertEqual(
                    result["order_id"],
                    final_order.pk,
                )

        # Further retries must return the same order.
        duplicate, duplicate_created = complete_checkout(
            retry_request,
            reference,
            payment_method="cash",
            delivery_methods={
                self.item_id: "online",
            },
        )

        self.assertFalse(duplicate_created)

        self.assertEqual(
            duplicate.pk,
            final_order.pk,
        )

        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(OrderItem.objects.count(), 1)

        print()
        print("Concurrent checkout outcomes:", statuses)
        print("Orders before retry:", orders_before_retry)
        print("Created on retry:", created_on_retry)
        print("Final order count:", Order.objects.count())
        print("Final order-item count:", OrderItem.objects.count())
