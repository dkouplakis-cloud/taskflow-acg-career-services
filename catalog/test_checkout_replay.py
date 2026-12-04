"""
HTTP regression tests for checkout replay and recovery.

All transactions execute against Django's isolated test database.
"""

from copy import deepcopy
from decimal import Decimal
from urllib.parse import urlencode
from unittest.mock import patch

import re

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse

from .cart import (
    CART_SESSION_KEY,
    CHECKOUT_ATTEMPT_SESSION_KEY,
)
from .checkout_attempt import CHECKOUT_ATTEMPT_TTL_SECONDS
from .models import (
    CartState,
    Category,
    CatalogItem,
    Order,
    OrderItem,
)


class CheckoutReplayTests(TestCase):

    @classmethod
    def setUpTestData(cls):

        User = get_user_model()

        cls.customer = User.objects.create_user(
            username="checkout_replay_customer",
        )

        cls.other_customer = User.objects.create_user(
            username="checkout_replay_other_customer",
        )

        cls.category = Category.objects.create(
            name="Checkout Replay Services",
            slug="checkout-replay-services",
            is_active=True,
        )

        cls.item = CatalogItem.objects.create(
            name="Checkout Replay Service",
            slug="checkout-replay-service",
            description="Checkout recovery test fixture.",
            category=cls.category,
            price=Decimal("15.00"),
            delivery_format="in_person",
            is_active=True,
            is_available=True,
        )

    def setUp(self):

        self.client = Client(
            enforce_csrf_checks=True,
        )

        self.client.force_login(self.customer)

        self.checkout_url = reverse("catalog:checkout")
        self.submit_url = reverse("catalog:place_order")
        self.cart_url = reverse("catalog:cart")

        self.cart = {
            str(self.item.pk): 1,
        }

        session = self.client.session

        session[CART_SESSION_KEY] = self.cart.copy()

        session.save()

        self.reference, self.token = self.open_checkout(
            self.client
        )


    def get_state(self, client=None):

        client = client or self.client

        return CartState.objects.get(
            session_id=client.session.session_key
        )

    def state_snapshot(self, client=None):

        client = client or self.client

        return CartState.objects.filter(
            session_id=client.session.session_key
        ).values().get()

    def add_new_cart(self, cart):

        for _ in range(cart[str(self.item.pk)]):

            response = self.client.post(
                reverse(
                    "catalog:add_to_cart",
                    kwargs={"slug": self.item.slug},
                ),
                {"csrfmiddlewaretoken": self.token},
            )

            self.assertEqual(response.status_code, 302)

        self.assertEqual(self.get_state().cart, cart)

    def assert_consumed_cart(self):

        state = self.get_state()

        self.assertEqual(state.cart, {})
        self.assertEqual(state.checkout_attempt, {})


    def open_checkout(self, client):

        response = client.get(self.checkout_url)

        self.assertEqual(response.status_code, 200)

        reference = response.context[
            "form"
        ].initial["checkout_reference"]

        match = re.search(
            r'name="csrfmiddlewaretoken"\s+value="([^"]+)"',
            response.content.decode("utf-8"),
        )

        self.assertIsNotNone(match)

        return str(reference), match.group(1)

    def checkout_data(self, **overrides):

        data = {
            "csrfmiddlewaretoken": self.token,
            "checkout_reference": self.reference,
            "payment_method": "cash",
            f"delivery_{self.item.pk}": "in_person",
        }

        data.update(overrides)

        return data

    def place_original_order(self):

        previous_revision = self.get_state().revision

        response = self.client.post(
            self.submit_url,
            self.checkout_data(),
        )

        self.assertEqual(response.status_code, 302)

        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(OrderItem.objects.count(), 1)

        order = Order.objects.get()

        self.assertEqual(order.user_id, self.customer.pk)

        self.assertEqual(
            str(order.checkout_reference),
            self.reference,
        )

        self.assertEqual(
            order.total_amount,
            Decimal("15.00"),
        )

        self.assertRedirects(
            response,
            self.confirmation_url(order),
            fetch_redirect_response=False,
        )

        self.assert_consumed_cart()

        self.assertEqual(
            self.get_state().revision,
            previous_revision + 1,
        )

        self.expected_cart_state = self.state_snapshot()

        return order

    def confirmation_url(self, order):

        return reverse(
            "catalog:order_confirmation",
            kwargs={"order_id": order.pk},
        )

    def assert_original_order_preserved(self, order):

        self.assertEqual(
            self.state_snapshot(),
            self.expected_cart_state,
        )

        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(OrderItem.objects.count(), 1)

        order.refresh_from_db()

        self.assertEqual(
            order.user_id,
            self.customer.pk,
        )

        self.assertEqual(
            order.total_amount,
            Decimal("15.00"),
        )

        self.assertEqual(
            str(order.checkout_reference),
            self.reference,
        )

        self.assertEqual(
            order.payment_method,
            Order.PaymentMethod.CASH,
        )

        self.assertEqual(
            order.payment_status,
            Order.PaymentStatus.PENDING,
        )

        self.assertEqual(
            order.items.get().quantity,
            1,
        )

    def test_completed_checkout_replay_recovers_original_order(self):

        order = self.place_original_order()

        for _ in range(3):

            response = self.client.post(
                self.submit_url,
                self.checkout_data(),
            )

            self.assertRedirects(
                response,
                self.confirmation_url(order),
                fetch_redirect_response=False,
            )

        self.assert_original_order_preserved(order)

        self.assert_consumed_cart()

    def test_old_reference_preserves_new_cart_and_attempt(self):

        order = self.place_original_order()

        new_cart = {
            str(self.item.pk): 2,
        }

        self.add_new_cart(new_cart)

        new_reference, _ = self.open_checkout(
            self.client
        )

        self.assertNotEqual(
            new_reference,
            self.reference,
        )

        new_attempt = deepcopy(
            self.get_state().checkout_attempt
        )

        self.expected_cart_state = self.state_snapshot()

        response = self.client.post(
            self.submit_url,
            self.checkout_data(),
        )

        self.assertRedirects(
            response,
            self.confirmation_url(order),
            fetch_redirect_response=False,
        )

        self.assertEqual(
            self.get_state().cart,
            new_cart,
        )

        self.assertEqual(
            self.get_state().checkout_attempt,
            new_attempt,
        )

        self.assert_original_order_preserved(order)

    def test_committed_order_recovered_after_catalogue_change(self):

        # Preserve the original session state to simulate
        # an order commit without successful session cleanup.

        old_attempt = deepcopy(
            self.get_state().checkout_attempt
        )

        old_attempt.pop("cart_revision", None)

        order = self.place_original_order()

        session = self.client.session

        session[CART_SESSION_KEY] = self.cart.copy()

        session[CHECKOUT_ATTEMPT_SESSION_KEY] = old_attempt

        session.save()

        # The completed order must remain recoverable even
        # if the catalogue has subsequently changed.

        CatalogItem.objects.filter(
            pk=self.item.pk
        ).update(
            price=Decimal("99.00"),
            is_available=False,
        )

        response = self.client.post(
            self.submit_url,
            self.checkout_data(),
        )

        self.assertRedirects(
            response,
            self.confirmation_url(order),
            fetch_redirect_response=False,
        )

        self.assert_original_order_preserved(order)

    def test_completed_order_recoverable_after_attempt_expiry(self):

        old_attempt = deepcopy(
            self.get_state().checkout_attempt
        )

        old_attempt.pop("cart_revision", None)

        order = self.place_original_order()

        expired_time = (
            old_attempt["issued_at"]
            + CHECKOUT_ATTEMPT_TTL_SECONDS
        )

        old_attempt["issued_at"] = 0

        session = self.client.session

        session[CART_SESSION_KEY] = self.cart.copy()

        session[CHECKOUT_ATTEMPT_SESSION_KEY] = old_attempt

        session.save()

        with patch(
            "catalog.checkout_state.time",
            return_value=expired_time,
        ):
            response = self.client.post(
                self.submit_url,
                self.checkout_data(),
            )

        self.assertRedirects(
            response,
            self.confirmation_url(order),
            fetch_redirect_response=False,
        )

        self.assert_original_order_preserved(order)

    def test_another_customer_cannot_recover_order(self):

        order = self.place_original_order()

        other_client = Client(
            enforce_csrf_checks=True,
        )

        other_client.force_login(
            self.other_customer
        )

        session = other_client.session

        session[CART_SESSION_KEY] = self.cart.copy()

        session.save()

        other_reference, other_token = (
            self.open_checkout(other_client)
        )

        self.assertNotEqual(
            other_reference,
            self.reference,
        )

        other_attempt = deepcopy(
            self.get_state(other_client).checkout_attempt
        )

        other_state = self.state_snapshot(other_client)

        response = other_client.post(
            self.submit_url,
            self.checkout_data(
                csrfmiddlewaretoken=other_token,
            ),
        )

        self.assertRedirects(
            response,
            self.cart_url,
            fetch_redirect_response=False,
        )

        self.assertEqual(
            self.get_state(other_client).cart,
            self.cart,
        )

        self.assertEqual(
            self.get_state(other_client).checkout_attempt,
            other_attempt,
        )

        self.assertEqual(
            self.state_snapshot(other_client),
            other_state,
        )

        response = other_client.get(
            self.confirmation_url(order)
        )

        self.assertEqual(response.status_code, 404)

        self.assert_original_order_preserved(order)

    def test_completed_reference_does_not_bypass_csrf(self):

        order = self.place_original_order()

        data = self.checkout_data()

        data.pop("csrfmiddlewaretoken")

        response = self.client.post(
            self.submit_url,
            data,
        )

        self.assertEqual(response.status_code, 403)

        self.assert_original_order_preserved(order)

    def test_expired_unused_reference_remains_invalid(self):

        state = self.get_state()

        attempt = deepcopy(state.checkout_attempt)

        attempt["issued_at"] = 0

        CartState.objects.filter(pk=state.pk).update(
            checkout_attempt=attempt,
        )

        original_state = self.state_snapshot()

        response = self.client.post(
            self.submit_url,
            self.checkout_data(),
        )

        self.assertRedirects(
            response,
            self.cart_url,
            fetch_redirect_response=False,
        )

        self.assertEqual(Order.objects.count(), 0)
        self.assertEqual(OrderItem.objects.count(), 0)

        self.assertEqual(
            self.get_state().cart,
            self.cart,
        )

        self.assertEqual(
            self.state_snapshot(),
            original_state,
        )

    def test_duplicate_reference_parameters_remain_invalid(self):

        order = self.place_original_order()

        data = list(
            self.checkout_data().items()
        )

        data.append(
            ("checkout_reference", self.reference)
        )

        response = self.client.post(
            self.submit_url,
            data=urlencode(data),
            content_type=(
                "application/x-www-form-urlencoded"
            ),
        )

        self.assertIn(
            response.status_code,
            (302, 400),
        )

        if response.status_code == 302:

            self.assertEqual(
                response.headers["Location"],
                self.cart_url,
            )

        self.assert_original_order_preserved(order)


    def test_replay_rejects_privileged_parameters(self):

        order = self.place_original_order()

        for field, value in (
            ("payment_status", "paid"),
            ("card_scenario", "approved"),
            ("total_amount", "0.00"),
            ("delivery_status", "completed"),
            ("user_id", str(self.other_customer.pk)),
            ("delivery_999999999", "online"),
        ):

            with self.subTest(field=field):

                response = self.client.post(
                    self.submit_url,
                    self.checkout_data(
                        **{field: value}
                    ),
                )

                self.assertRedirects(
                    response,
                    self.cart_url,
                    fetch_redirect_response=False,
                )

                self.assert_original_order_preserved(order)

    def test_replay_rejects_duplicate_non_reference_fields(self):

        order = self.place_original_order()

        for field, value in (
            ("payment_method", "card"),
            (f"delivery_{self.item.pk}", "online"),
            ("csrfmiddlewaretoken", self.token),
        ):

            with self.subTest(field=field):

                data = list(
                    self.checkout_data().items()
                )

                data.append((field, value))

                response = self.client.post(
                    self.submit_url,
                    data=urlencode(data),
                    content_type=(
                        "application/x-www-form-urlencoded"
                    ),
                )

                self.assertRedirects(
                    response,
                    self.cart_url,
                    fetch_redirect_response=False,
                )

                self.assert_original_order_preserved(order)

    def test_replay_rejects_unexpected_file_upload(self):

        order = self.place_original_order()

        upload = SimpleUploadedFile(
            "unexpected.txt",
            b"Isolated checkout replay test",
            content_type="text/plain",
        )

        response = self.client.post(
            self.submit_url,
            self.checkout_data(
                attachment=upload,
            ),
        )

        self.assertRedirects(
            response,
            self.cart_url,
            fetch_redirect_response=False,
        )

        self.assert_original_order_preserved(order)

    def test_replay_rejects_query_parameters(self):

        order = self.place_original_order()

        response = self.client.post(
            self.submit_url + "?payment_status=paid",
            self.checkout_data(),
        )

        self.assertRedirects(
            response,
            self.cart_url,
            fetch_redirect_response=False,
        )

        self.assert_original_order_preserved(order)

    def test_replay_rejects_invalid_csrf_and_foreign_origin(self):

        order = self.place_original_order()

        response = self.client.post(
            self.submit_url,
            self.checkout_data(
                csrfmiddlewaretoken="invalid-token",
            ),
        )

        self.assertEqual(response.status_code, 403)

        self.assert_original_order_preserved(order)

        response = self.client.post(
            self.submit_url,
            self.checkout_data(),
            HTTP_ORIGIN="https://untrusted.example",
        )

        self.assertEqual(response.status_code, 403)

        self.assert_original_order_preserved(order)

    def test_replay_never_reprocesses_payment_or_updates_order(self):

        order = self.place_original_order()

        original_order = Order.objects.filter(
            pk=order.pk
        ).values().get()

        original_items = list(
            order.items.order_by("pk").values()
        )

        original_session = deepcopy(
            dict(self.client.session)
        )

        with patch(
            "catalog.checkout_views.complete_state_checkout"
        ) as transaction_service:

            with patch(
                "catalog.checkout_forms.evaluate_test_card"
            ) as payment_service:

                response = self.client.post(
                    self.submit_url,
                    self.checkout_data(
                        payment_method="card",
                        cardholder_name="TEST CUSTOMER",
                        card_number="4242 4242 4242 4242",
                        expiry_date="12/99",
                        security_code="123",
                    ),
                )

                transaction_service.assert_not_called()

                payment_service.assert_not_called()

        self.assertRedirects(
            response,
            self.confirmation_url(order),
            fetch_redirect_response=False,
        )

        self.assertEqual(
            Order.objects.filter(
                pk=order.pk
            ).values().get(),
            original_order,
        )

        self.assertEqual(
            list(order.items.order_by("pk").values()),
            original_items,
        )

        self.assertEqual(
            dict(self.client.session),
            original_session,
        )

        self.assert_original_order_preserved(order)

    def test_new_checkout_remains_usable_after_old_order_replay(self):

        original_order = self.place_original_order()

        new_cart = {
            str(self.item.pk): 2,
        }

        self.add_new_cart(new_cart)

        new_reference, new_token = self.open_checkout(
            self.client
        )

        new_state = self.state_snapshot()

        self.assertNotEqual(
            new_reference,
            self.reference,
        )

        response = self.client.post(
            self.submit_url,
            self.checkout_data(
                csrfmiddlewaretoken=new_token,
            ),
        )

        self.assertRedirects(
            response,
            self.confirmation_url(original_order),
            fetch_redirect_response=False,
        )

        self.assertEqual(
            self.get_state().cart,
            new_cart,
        )

        self.assertEqual(
            self.state_snapshot(),
            new_state,
        )

        response = self.client.post(
            self.submit_url,
            self.checkout_data(
                checkout_reference=new_reference,
                csrfmiddlewaretoken=new_token,
            ),
        )

        new_order = Order.objects.get(
            checkout_reference=new_reference,
        )

        self.assertRedirects(
            response,
            self.confirmation_url(new_order),
            fetch_redirect_response=False,
        )

        self.assertEqual(Order.objects.count(), 2)

        self.assertEqual(OrderItem.objects.count(), 2)

        self.assertEqual(
            new_order.user_id,
            self.customer.pk,
        )

        self.assertEqual(
            new_order.total_amount,
            Decimal("30.00"),
        )

        self.assertEqual(
            new_order.items.get().quantity,
            2,
        )

        original_order.refresh_from_db()

        self.assertEqual(
            original_order.total_amount,
            Decimal("15.00"),
        )

        self.assertEqual(
            original_order.items.get().quantity,
            1,
        )

        self.assert_consumed_cart()

        response = self.client.post(
            self.submit_url,
            self.checkout_data(
                csrfmiddlewaretoken=new_token,
            ),
        )

        self.assertRedirects(
            response,
            self.confirmation_url(original_order),
            fetch_redirect_response=False,
        )

        self.assertEqual(Order.objects.count(), 2)

        self.assertEqual(OrderItem.objects.count(), 2)
