"""
Security and business logic regression tests for checkout transactions.

All payments are simulated and all database writes occur
inside Django's isolated test database.
"""

import sqlite3

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import IntegrityError, OperationalError, transaction
from django.test import TestCase

from .cart import CART_SESSION_KEY
from .checkout_attempt import (
    CHECKOUT_ATTEMPT_SESSION_KEY,
    issue_checkout_attempt,
)
from .checkout_service import (
    CheckoutError,
    get_checkout_quote,
)
from .checkout_transaction import complete_checkout
from .models import Category, CatalogItem, Order, OrderItem


class CheckoutTransactionTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(
            username="transaction_student",
            password="TransactionTest!2026",
        )

        cls.other_user = get_user_model().objects.create_user(
            username="other_transaction_student",
            password="TransactionTest!2026",
        )

        cls.category = Category.objects.create(
            name="Transaction Test Services",
            slug="transaction-test-services",
            is_active=True,
        )

        cls.online_service = CatalogItem.objects.create(
            name="Online CV Review",
            slug="transaction-online-cv-review",
            description="Checkout transaction regression fixture.",
            category=cls.category,
            image="catalog/items/transaction-test.jpg",
            price=Decimal("15.00"),
            delivery_format=CatalogItem.DeliveryFormat.ONLINE,
            is_active=True,
            is_available=True,
        )

        cls.hybrid_service = CatalogItem.objects.create(
            name="Hybrid Interview Workshop",
            slug="transaction-hybrid-interview",
            description="Checkout transaction regression fixture.",
            category=cls.category,
            image="catalog/items/transaction-test.jpg",
            price=Decimal("25.00"),
            delivery_format=CatalogItem.DeliveryFormat.HYBRID,
            is_active=True,
            is_available=True,
        )

    def setUp(self):
        self.online_id = str(self.online_service.pk)
        self.hybrid_id = str(self.hybrid_service.pk)

    def prepare_checkout(self, cart=None, user=None):
        if cart is None:
            cart = {self.online_id: 2}

        if user is None:
            user = self.user

        request = SimpleNamespace(
            user=user,
            session={
                CART_SESSION_KEY: cart.copy(),
            },
        )

        attempt = issue_checkout_attempt(
            request,
            get_checkout_quote(cart),
        )

        return request, str(attempt.reference)

    def submit(
        self,
        request,
        reference,
        *,
        payment_method="cash",
        delivery_methods=None,
        card_scenario=None,
    ):
        if delivery_methods is None:
            delivery_methods = {
                self.online_id: "online",
            }

        return complete_checkout(
            request,
            reference,
            payment_method=payment_method,
            delivery_methods=delivery_methods,
            card_scenario=card_scenario,
        )

    def assert_no_orders(self):
        self.assertEqual(Order.objects.count(), 0)
        self.assertEqual(OrderItem.objects.count(), 0)

    def test_cash_checkout_persists_correct_payment_and_delivery(self):
        request, reference = self.prepare_checkout()

        order, created = self.submit(request, reference)

        self.assertTrue(created)

        order.refresh_from_db()

        self.assertEqual(order.user, self.user)
        self.assertEqual(str(order.checkout_reference), reference)
        self.assertEqual(order.status, Order.OrderStatus.PLACED)
        self.assertEqual(order.payment_method, Order.PaymentMethod.CASH)
        self.assertEqual(order.payment_status, Order.PaymentStatus.PENDING)
        self.assertEqual(order.delivery_method, Order.DeliveryMethod.ONLINE)
        self.assertEqual(order.delivery_status, Order.DeliveryStatus.PENDING)
        self.assertEqual(order.total_amount, Decimal("30.00"))

        line = order.items.get()

        self.assertEqual(line.catalog_item, self.online_service)
        self.assertEqual(line.item_name, self.online_service.name)
        self.assertEqual(line.quantity, 2)
        self.assertEqual(line.unit_price, Decimal("15.00"))
        self.assertEqual(line.delivery_method, "online")
        self.assertEqual(line.subtotal, Decimal("30.00"))

        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(OrderItem.objects.count(), 1)

    def test_approved_simulated_card_checkout(self):
        request, reference = self.prepare_checkout()

        order, created = self.submit(
            request,
            reference,
            payment_method="card",
            card_scenario="approved",
        )

        self.assertTrue(created)

        order.refresh_from_db()

        self.assertEqual(order.payment_method, Order.PaymentMethod.CARD)
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)
        self.assertEqual(order.total_amount, Decimal("30.00"))
        self.assertEqual(order.delivery_status, Order.DeliveryStatus.PENDING)

    def test_declined_simulated_card_creates_no_order(self):
        request, reference = self.prepare_checkout()

        with self.assertRaisesMessage(CheckoutError, "declined"):
            self.submit(
                request,
                reference,
                payment_method="card",
                card_scenario="declined",
            )

        self.assert_no_orders()

        self.assertEqual(
            request.session[CART_SESSION_KEY],
            {self.online_id: 2},
        )

        # The same valid attempt can be retried after decline.
        order, created = self.submit(
            request,
            reference,
            payment_method="card",
            card_scenario="approved",
        )

        self.assertTrue(created)
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)
        self.assertEqual(Order.objects.count(), 1)

    def test_free_order_requires_no_payment(self):
        CatalogItem.objects.filter(
            pk=self.online_service.pk
        ).update(price=Decimal("0.00"))

        request, reference = self.prepare_checkout()

        with self.assertRaises(CheckoutError):
            self.submit(request, reference, payment_method="cash")

        self.assert_no_orders()

        order, created = self.submit(
            request,
            reference,
            payment_method="not_required",
        )

        self.assertTrue(created)
        self.assertEqual(order.total_amount, Decimal("0.00"))
        self.assertEqual(order.payment_method, Order.PaymentMethod.NOT_REQUIRED)
        self.assertEqual(order.payment_status, Order.PaymentStatus.NOT_REQUIRED)

    def test_rejects_invalid_payment_methods_and_scenarios(self):
        request, reference = self.prepare_checkout()

        invalid_options = (
            (None, None),
            ("", None),
            (True, None),
            ("not_required", None),
            ("not_recorded", None),
            ("paid", None),
            ("1 OR 1=1", None),
            ("x" * 10000, None),
            ("cash", "approved"),
            ("card", None),
            ("card", ""),
            ("card", "invalid"),
            ("card", True),
        )

        for method, scenario in invalid_options:
            with self.subTest(method=repr(method)[:60], scenario=scenario):
                with self.assertRaises(CheckoutError):
                    self.submit(
                        request,
                        reference,
                        payment_method=method,
                        card_scenario=scenario,
                    )

                self.assert_no_orders()

    def test_rejects_incompatible_delivery_methods(self):
        request, reference = self.prepare_checkout()

        invalid_methods = (
            "in_person",
            "hybrid",
            "mixed",
            "not_recorded",
            "completed",
            "",
            None,
            True,
            [],
        )

        for method in invalid_methods:
            with self.subTest(method=method):
                with self.assertRaises(CheckoutError):
                    self.submit(
                        request,
                        reference,
                        delivery_methods={
                            self.online_id: method,
                        },
                    )

                self.assert_no_orders()

    def test_rejects_missing_or_extra_delivery_selections(self):
        request, reference = self.prepare_checkout()

        invalid_selections = (
            {},
            [],
            "online",
            {self.online_id: "online", "999999": "online"},
            {self.online_service.pk: "online"},
        )

        for selections in invalid_selections:
            with self.subTest(selections=selections):
                with self.assertRaises(CheckoutError):
                    self.submit(
                        request,
                        reference,
                        delivery_methods=selections,
                    )

                self.assert_no_orders()

    def test_hybrid_service_accepts_supported_delivery_options(self):
        for method in ("in_person", "online", "hybrid"):
            with self.subTest(method=method):
                request, reference = self.prepare_checkout({
                    self.hybrid_id: 1,
                })

                order, created = self.submit(
                    request,
                    reference,
                    delivery_methods={
                        self.hybrid_id: method,
                    },
                )

                self.assertTrue(created)
                self.assertEqual(order.delivery_method, method)
                self.assertEqual(order.items.get().delivery_method, method)

        self.assertEqual(Order.objects.count(), 3)

    def test_mixed_delivery_order_persists_individual_methods(self):
        request, reference = self.prepare_checkout({
            self.online_id: 2,
            self.hybrid_id: 1,
        })

        order, created = self.submit(
            request,
            reference,
            delivery_methods={
                self.online_id: "online",
                self.hybrid_id: "in_person",
            },
        )

        self.assertTrue(created)
        self.assertEqual(order.total_amount, Decimal("55.00"))
        self.assertEqual(order.delivery_method, Order.DeliveryMethod.MIXED)

        methods = {
            str(line.catalog_item_id): line.delivery_method
            for line in order.items.all()
        }

        self.assertEqual(methods, {
            self.online_id: "online",
            self.hybrid_id: "in_person",
        })

    def test_rejects_price_changes_after_checkout_review(self):
        request, reference = self.prepare_checkout()

        CatalogItem.objects.filter(
            pk=self.online_service.pk
        ).update(price=Decimal("20.00"))

        with self.assertRaisesMessage(CheckoutError, "has changed"):
            self.submit(request, reference)

        self.assert_no_orders()

    def test_rejects_quantity_changes_after_checkout_review(self):
        request, reference = self.prepare_checkout()

        request.session[CART_SESSION_KEY][self.online_id] = 3

        with self.assertRaisesMessage(CheckoutError, "has changed"):
            self.submit(request, reference)

        self.assert_no_orders()

    def test_rejects_service_that_becomes_unavailable(self):
        request, reference = self.prepare_checkout()

        CatalogItem.objects.filter(
            pk=self.online_service.pk
        ).update(is_available=False)

        with self.assertRaises(CheckoutError):
            self.submit(request, reference)

        self.assert_no_orders()

    def test_duplicate_reference_returns_original_order(self):
        request, reference = self.prepare_checkout()

        original, created = self.submit(request, reference)

        self.assertTrue(created)

        # Simulate another submission of an already processed
        # reference, even if the cart contents have changed.
        request.session[CART_SESSION_KEY] = {
            self.hybrid_id: 1,
        }

        duplicate, created_again = self.submit(
            request,
            reference,
            payment_method="card",
            card_scenario="approved",
            delivery_methods={
                self.hybrid_id: "in_person",
            },
        )

        self.assertFalse(created_again)
        self.assertEqual(original.pk, duplicate.pk)
        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(OrderItem.objects.count(), 1)

        duplicate.refresh_from_db()

        self.assertEqual(duplicate.payment_method, Order.PaymentMethod.CASH)
        self.assertEqual(duplicate.payment_status, Order.PaymentStatus.PENDING)
        self.assertEqual(duplicate.total_amount, Decimal("30.00"))

        self.assertEqual(
            request.session[CART_SESSION_KEY],
            {self.hybrid_id: 1},
        )

    def test_rejects_reference_from_another_session(self):
        first_request, reference = self.prepare_checkout()
        second_request, _ = self.prepare_checkout()

        with self.assertRaises(CheckoutError):
            self.submit(second_request, reference)

        self.assert_no_orders()

    def test_existing_reference_cannot_disclose_another_users_order(self):
        first_request, reference = self.prepare_checkout()

        original, _ = self.submit(first_request, reference)

        second_request, _ = self.prepare_checkout(
            user=self.other_user,
        )

        # Simulate an internal reference collision or corrupt
        # session record, not an ordinary browser operation.
        second_request.session[
            CHECKOUT_ATTEMPT_SESSION_KEY
        ]["reference"] = reference

        with self.assertRaises(CheckoutError):
            self.submit(second_request, reference)

        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(Order.objects.get().pk, original.pk)
        self.assertEqual(Order.objects.get().user, self.user)

    def test_rejects_account_deactivated_after_review(self):
        request, reference = self.prepare_checkout()

        # Keep the original request user object unchanged,
        # so the database-level account check is exercised.
        get_user_model().objects.filter(
            pk=self.user.pk
        ).update(is_active=False)

        self.assertTrue(request.user.is_active)

        with self.assertRaisesMessage(CheckoutError, "account cannot"):
            self.submit(request, reference)

        self.assert_no_orders()

    def test_order_item_integrity_failure_rolls_back_order(self):
        request, reference = self.prepare_checkout()

        with patch(
            "catalog.checkout_service.OrderItem.objects.bulk_create",
            side_effect=IntegrityError("Simulated order-item failure"),
        ):
            with self.assertRaises(IntegrityError):
                self.submit(request, reference)

        self.assert_no_orders()

        self.assertEqual(
            request.session[CART_SESSION_KEY],
            {self.online_id: 2},
        )

    def test_database_enforces_checkout_reference_uniqueness(self):
        request, reference = self.prepare_checkout()

        original, _ = self.submit(request, reference)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Order.objects.create(
                    user=self.other_user,
                    total_amount=Decimal("1.00"),
                    checkout_reference=original.checkout_reference,
                )

        self.assertEqual(Order.objects.count(), 1)

    def test_sqlite_busy_error_produces_controlled_checkout_error(self):
        request, reference = self.prepare_checkout()

        sqlite_error = sqlite3.OperationalError(
            "database is locked"
        )

        sqlite_error.sqlite_errorcode = sqlite3.SQLITE_BUSY

        error = OperationalError("database is locked")
        error.__cause__ = sqlite_error

        with patch(
            "catalog.checkout_transaction._persist_order",
            side_effect=error,
        ):
            with self.assertRaisesMessage(
                CheckoutError,
                "temporarily busy",
            ):
                self.submit(request, reference)

        self.assert_no_orders()

        self.assertEqual(
            request.session[CART_SESSION_KEY],
            {self.online_id: 2},
        )

        # Retry after the simulated database contention ends.
        order, created = self.submit(request, reference)

        self.assertTrue(created)
        self.assertEqual(Order.objects.count(), 1)

    def test_unrelated_database_operational_errors_are_not_hidden(self):
        request, reference = self.prepare_checkout()

        with patch(
            "catalog.checkout_transaction._persist_order",
            side_effect=OperationalError("Unexpected database error"),
        ):
            with self.assertRaises(OperationalError):
                self.submit(request, reference)

        self.assert_no_orders()
