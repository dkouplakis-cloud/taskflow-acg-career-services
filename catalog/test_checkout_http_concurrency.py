"""
Concurrent HTTP regression tests for authoritative carts.

Independent clients share one authenticated session.
Each worker uses its own database connection.

All operations run against Django's isolated test database.
"""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from decimal import Decimal
from threading import Barrier, Event
from unittest.mock import patch

import re

from django.contrib.auth import get_user_model
from django.db import close_old_connections, connections
from django.test import Client, TransactionTestCase
from django.urls import reverse

from . import cart_views, checkout_views
from .models import (
    CartState,
    CatalogItem,
    Category,
    Order,
    OrderItem,
)


class CheckoutHTTPConcurrencyTests(TransactionTestCase):

    def setUp(self):

        self.customer = get_user_model().objects.create_user(
            username="http_concurrency_customer",
        )

        self.category = Category.objects.create(
            name="HTTP Concurrency Services",
            slug="http-concurrency-services",
            is_active=True,
        )

        self.item = CatalogItem.objects.create(
            name="HTTP Concurrency Service",
            slug="http-concurrency-service",
            category=self.category,
            price=Decimal("15.00"),
            delivery_format="in_person",
            is_active=True,
            is_available=True,
        )

        self.item_id = str(self.item.pk)

        self.client = Client(
            enforce_csrf_checks=True,
        )

        self.client.force_login(self.customer)

        self.session_key = (
            self.client.session.session_key
        )

        CartState.objects.create(
            session_id=self.session_key,
            user=self.customer,
            cart={self.item_id: 1},
            checkout_attempt={},
            revision=0,
        )

        self.add_url = reverse(
            "catalog:add_to_cart",
            kwargs={"slug": self.item.slug},
        )

        self.checkout_url = reverse(
            "catalog:checkout"
        )

        self.submit_url = reverse(
            "catalog:place_order"
        )

        response = self.client.get(
            self.checkout_url
        )

        self.assertEqual(
            response.status_code,
            200,
        )

        self.reference = str(
            response.context["form"].initial[
                "checkout_reference"
            ]
        )

        token = re.search(
            r'name="csrfmiddlewaretoken"\s+value="([^"]+)"',
            response.content.decode("utf-8"),
        )

        self.assertIsNotNone(token)

        self.csrf_token = token.group(1)

        self.cookies = deepcopy(
            self.client.cookies
        )

        self.initial_state = self.state_snapshot()

    def get_state(self):

        return CartState.objects.get(
            session_id=self.session_key,
            user=self.customer,
        )

    def state_snapshot(self):

        return CartState.objects.filter(
            session_id=self.session_key,
            user=self.customer,
        ).values().get()

    def checkout_data(self):

        return {
            "csrfmiddlewaretoken": self.csrf_token,
            "checkout_reference": self.reference,
            "payment_method": "cash",
            f"delivery_{self.item.pk}": "in_person",
        }

    def new_client(self):

        client = Client(
            enforce_csrf_checks=True,
        )

        client.cookies = deepcopy(
            self.cookies
        )

        return client

    def request_worker(self, url, data):

        close_old_connections()

        try:

            client = self.new_client()

            response = client.post(
                url,
                data=deepcopy(data),
            )

            return {
                "status": response.status_code,
                "location": response.headers.get(
                    "Location"
                ),
                "retry_after": response.headers.get(
                    "Retry-After"
                ),
            }

        finally:

            connections.close_all()

    def run_concurrently(
        self,
        *,
        target,
        operation,
        url,
        data,
    ):

        barrier = Barrier(2, timeout=15)

        def synchronized_operation(*args, **kwargs):

            # Both HTTP requests reach the relevant service
            # boundary before either acquires its write lock.
            barrier.wait()

            return operation(*args, **kwargs)

        with patch(
            target,
            side_effect=synchronized_operation,
        ):

            with ThreadPoolExecutor(
                max_workers=2
            ) as executor:

                futures = [
                    executor.submit(
                        self.request_worker,
                        url,
                        data,
                    )
                    for _ in range(2)
                ]

                results = [
                    future.result(timeout=45)
                    for future in futures
                ]

        self.assertFalse(barrier.broken)

        return results

    def assert_controlled_result(self, result):

        self.assertIn(
            result["status"],
            (302, 503),
            msg=str(result),
        )

        if result["status"] == 503:

            self.assertEqual(
                result["retry_after"],
                "2",
            )

    def test_concurrent_additions_do_not_lose_cart_updates(self):

        data = {
            "csrfmiddlewaretoken": self.csrf_token,
        }

        results = self.run_concurrently(
            target="catalog.cart_views.mutate_cart",
            operation=cart_views.mutate_cart,
            url=self.add_url,
            data=data,
        )

        for result in results:
            self.assert_controlled_result(result)

        successful_requests = sum(
            result["status"] == 302
            for result in results
        )

        state = self.get_state()

        # Every successful addition must be reflected
        # exactly once in the authoritative cart.
        self.assertEqual(
            state.cart,
            {
                self.item_id:
                    1 + successful_requests,
            },
        )

        self.assertEqual(
            state.revision,
            self.initial_state["revision"]
            + successful_requests,
        )

        if successful_requests:

            self.assertEqual(
                state.checkout_attempt,
                {},
            )

        else:

            self.assertEqual(
                self.state_snapshot(),
                self.initial_state,
            )

        # Retry only requests explicitly rejected as busy.
        for result in results:

            if result["status"] == 503:

                response = self.new_client().post(
                    self.add_url,
                    data=data,
                )

                self.assertEqual(
                    response.status_code,
                    302,
                )

        state = self.get_state()

        self.assertEqual(
            state.cart,
            {self.item_id: 3},
        )

        self.assertEqual(
            state.revision,
            self.initial_state["revision"] + 2,
        )

        self.assertEqual(
            state.checkout_attempt,
            {},
        )

        self.assertEqual(
            Order.objects.count(),
            0,
        )

        print(
            "\nConcurrent cart addition statuses:",
            [result["status"] for result in results],
        )

        print(
            "Successful additions before retry:",
            successful_requests,
        )

        print(
            "Final cart quantity:",
            state.cart[self.item_id],
        )

        print(
            "Final cart revision:",
            state.revision,
        )

    def test_concurrent_checkout_creates_exactly_one_order(self):

        results = self.run_concurrently(
            target="catalog.checkout_views.locked_cart_session",
            operation=checkout_views.locked_cart_session,
            url=self.submit_url,
            data=self.checkout_data(),
        )

        for result in results:
            self.assert_controlled_result(result)

        orders_before_retry = Order.objects.count()

        self.assertLessEqual(
            orders_before_retry,
            1,
        )

        self.assertEqual(
            OrderItem.objects.count(),
            orders_before_retry,
        )

        successful_requests = [
            result
            for result in results
            if result["status"] == 302
        ]

        if successful_requests:

            self.assertEqual(
                orders_before_retry,
                1,
            )

            order = Order.objects.get()

            confirmation_url = reverse(
                "catalog:order_confirmation",
                kwargs={"order_id": order.pk},
            )

            for result in successful_requests:

                self.assertEqual(
                    result["location"],
                    confirmation_url,
                )

        else:

            self.assertEqual(
                orders_before_retry,
                0,
            )

            self.assertEqual(
                self.state_snapshot(),
                self.initial_state,
            )

        # Replay every temporarily rejected submission
        # using its original checkout reference.
        for result in results:

            if result["status"] == 503:

                response = self.new_client().post(
                    self.submit_url,
                    data=self.checkout_data(),
                )

                self.assertEqual(
                    response.status_code,
                    302,
                )

                order = Order.objects.get()

                self.assertRedirects(
                    response,
                    reverse(
                        "catalog:order_confirmation",
                        kwargs={"order_id": order.pk},
                    ),
                    fetch_redirect_response=False,
                )

        self.assertEqual(
            Order.objects.count(),
            1,
        )

        self.assertEqual(
            OrderItem.objects.count(),
            1,
        )

        order = Order.objects.get()

        self.assertEqual(
            order.user_id,
            self.customer.pk,
        )

        self.assertEqual(
            str(order.checkout_reference),
            self.reference,
        )

        self.assertEqual(
            order.total_amount,
            Decimal("15.00"),
        )

        self.assertEqual(
            order.payment_method,
            Order.PaymentMethod.CASH,
        )

        self.assertEqual(
            order.payment_status,
            Order.PaymentStatus.PENDING,
        )

        line = order.items.get()

        self.assertEqual(line.quantity, 1)
        self.assertEqual(line.catalog_item_id, self.item.pk)

        state = self.get_state()

        self.assertEqual(state.cart, {})
        self.assertEqual(state.checkout_attempt, {})

        self.assertEqual(
            state.revision,
            self.initial_state["revision"] + 1,
        )

        original_state = self.state_snapshot()

        # An additional replay must recover the same order
        # without consuming the cart a second time.
        response = self.new_client().post(
            self.submit_url,
            data=self.checkout_data(),
        )

        self.assertRedirects(
            response,
            reverse(
                "catalog:order_confirmation",
                kwargs={"order_id": order.pk},
            ),
            fetch_redirect_response=False,
        )

        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(OrderItem.objects.count(), 1)

        self.assertEqual(
            self.state_snapshot(),
            original_state,
        )

        print(
            "\nConcurrent checkout HTTP statuses:",
            [result["status"] for result in results],
        )

        print(
            "Orders before retry:",
            orders_before_retry,
        )

        print(
            "Final order count:",
            Order.objects.count(),
        )

        print(
            "Final order-item count:",
            OrderItem.objects.count(),
        )

        print(
            "Final authoritative cart:",
            state.cart,
        )


    def run_paused_request(
        self,
        *,
        target,
        operation,
        url,
        data,
        competing_request,
    ):
        """Control the execution order of two overlapping requests."""

        entered = Event()
        release = Event()

        def paused_operation(*args, **kwargs):

            entered.set()

            if not release.wait(timeout=15):
                raise TimeoutError(
                    "Competing request did not complete."
                )

            return operation(*args, **kwargs)

        with patch(
            target,
            side_effect=paused_operation,
        ):

            with ThreadPoolExecutor(
                max_workers=1
            ) as executor:

                future = executor.submit(
                    self.request_worker,
                    url,
                    data,
                )

                try:

                    self.assertTrue(
                        entered.wait(timeout=15),
                        "Request did not reach service boundary.",
                    )

                    competing_result = competing_request()

                finally:

                    release.set()

                paused_result = future.result(timeout=45)

        return paused_result, competing_result

    def test_cart_mutation_invalidates_overlapping_checkout(self):

        initial_revision = self.initial_state["revision"]

        def add_service():

            return self.new_client().post(
                self.add_url,
                data={
                    "csrfmiddlewaretoken": self.csrf_token,
                },
            )

        checkout_result, addition_response = (
            self.run_paused_request(
                target=(
                    "catalog.checkout_views.complete_state_checkout"
                ),
                operation=checkout_views.complete_state_checkout,
                url=self.submit_url,
                data=self.checkout_data(),
                competing_request=add_service,
            )
        )

        self.assertEqual(
            addition_response.status_code,
            302,
        )

        self.assertEqual(
            checkout_result["status"],
            302,
        )

        self.assertEqual(
            checkout_result["location"],
            self.checkout_url,
        )

        self.assertEqual(Order.objects.count(), 0)
        self.assertEqual(OrderItem.objects.count(), 0)

        state = self.get_state()

        self.assertEqual(
            state.cart,
            {self.item_id: 2},
        )

        self.assertEqual(
            state.revision,
            initial_revision + 1,
        )

        self.assertEqual(
            state.checkout_attempt,
            {},
        )

        # A fresh review must authorize the updated cart.
        customer_client = self.new_client()

        response = customer_client.get(
            self.checkout_url
        )

        self.assertEqual(response.status_code, 200)

        new_reference = str(
            response.context["form"].initial[
                "checkout_reference"
            ]
        )

        self.assertNotEqual(
            new_reference,
            self.reference,
        )

        data = self.checkout_data()
        data["checkout_reference"] = new_reference

        response = customer_client.post(
            self.submit_url,
            data=data,
        )

        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(OrderItem.objects.count(), 1)

        order = Order.objects.get()

        self.assertRedirects(
            response,
            reverse(
                "catalog:order_confirmation",
                kwargs={"order_id": order.pk},
            ),
            fetch_redirect_response=False,
        )

        self.assertEqual(
            str(order.checkout_reference),
            new_reference,
        )

        self.assertEqual(
            order.total_amount,
            Decimal("30.00"),
        )

        self.assertEqual(
            order.items.get().quantity,
            2,
        )

        state = self.get_state()

        self.assertEqual(state.cart, {})
        self.assertEqual(state.checkout_attempt, {})

        self.assertEqual(
            state.revision,
            initial_revision + 2,
        )

        print(
            "\nCart mutation wins: stale checkout rejected."
        )

        print(
            "Updated checkout total:",
            order.total_amount,
        )

        print(
            "Purchased quantity:",
            order.items.get().quantity,
        )

    def test_checkout_preserves_overlapping_new_cart_addition(self):

        initial_revision = self.initial_state["revision"]

        def submit_checkout():

            return self.new_client().post(
                self.submit_url,
                data=self.checkout_data(),
            )

        addition_result, checkout_response = (
            self.run_paused_request(
                target="catalog.cart_views.mutate_cart",
                operation=cart_views.mutate_cart,
                url=self.add_url,
                data={
                    "csrfmiddlewaretoken": self.csrf_token,
                },
                competing_request=submit_checkout,
            )
        )

        self.assertEqual(
            addition_result["status"],
            302,
        )

        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(OrderItem.objects.count(), 1)

        order = Order.objects.get()

        confirmation_url = reverse(
            "catalog:order_confirmation",
            kwargs={"order_id": order.pk},
        )

        self.assertRedirects(
            checkout_response,
            confirmation_url,
            fetch_redirect_response=False,
        )

        self.assertEqual(
            str(order.checkout_reference),
            self.reference,
        )

        self.assertEqual(
            order.total_amount,
            Decimal("15.00"),
        )

        self.assertEqual(
            order.items.get().quantity,
            1,
        )

        state = self.get_state()

        self.assertEqual(
            state.cart,
            {self.item_id: 1},
        )

        self.assertEqual(
            state.revision,
            initial_revision + 2,
        )

        self.assertEqual(
            state.checkout_attempt,
            {},
        )

        # Authorize the new cart.
        customer_client = self.new_client()

        response = customer_client.get(
            self.checkout_url
        )

        self.assertEqual(response.status_code, 200)

        new_reference = str(
            response.context["form"].initial[
                "checkout_reference"
            ]
        )

        self.assertNotEqual(
            new_reference,
            self.reference,
        )

        newer_cart_state = self.state_snapshot()

        original_order = Order.objects.filter(
            pk=order.pk,
        ).values().get()

        original_items = list(
            order.items.order_by("pk").values()
        )

        # Replay the original completed checkout.
        response = customer_client.post(
            self.submit_url,
            data=self.checkout_data(),
        )

        self.assertRedirects(
            response,
            confirmation_url,
            fetch_redirect_response=False,
        )

        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(OrderItem.objects.count(), 1)

        self.assertEqual(
            self.state_snapshot(),
            newer_cart_state,
        )

        self.assertEqual(
            Order.objects.filter(
                pk=order.pk,
            ).values().get(),
            original_order,
        )

        self.assertEqual(
            list(order.items.order_by("pk").values()),
            original_items,
        )

        print(
            "\nCheckout wins: subsequent cart addition preserved."
        )

        print(
            "Original order total:",
            order.total_amount,
        )

        print(
            "New authoritative cart quantity:",
            self.get_state().cart[self.item_id],
        )

        print(
            "New checkout authorization preserved: VERIFIED"
        )
