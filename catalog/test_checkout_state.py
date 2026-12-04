"""
Regression tests for authoritative checkout authorization.
"""

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.sessions.backends.db import SessionStore
from django.test import Client, TestCase

from core.models import UserProfile

from .cart import (
    CART_SESSION_KEY,
    CHECKOUT_ATTEMPT_SESSION_KEY,
)
from .cart_state_services import (
    CART_ADD,
    CART_UPDATE,
    CartStateAccessError,
    initialized_cart_state,
    mutate_cart,
    read_cart_snapshot,
)
from .checkout_attempt import (
    CHECKOUT_ATTEMPT_TTL_SECONDS,
    get_quote_fingerprint,
)
from .checkout_service import CheckoutError
from .checkout_state import (
    _consume_checkout_cart,
    complete_state_checkout,
    prepare_checkout,
    validate_state_checkout,
)
from .models import (
    CartState,
    CatalogItem,
    Category,
    Order,
    OrderItem,
)


class CheckoutStateTests(TestCase):

    @classmethod
    def setUpTestData(cls):

        cls.customer = get_user_model().objects.create_user(
            username="authoritative_checkout_customer",
        )

        category = Category.objects.create(
            name="Authoritative Checkout Services",
            slug="authoritative-checkout-services",
            is_active=True,
        )

        cls.item = CatalogItem.objects.create(
            name="Authoritative Checkout Service",
            slug="authoritative-checkout-service",
            description="Checkout authorization fixture.",
            category=category,
            price="15.00",
            delivery_format="in_person",
            is_active=True,
            is_available=True,
        )

    def setUp(self):

        self.client = Client()

        self.client.force_login(self.customer)

        self.item_id = str(self.item.pk)

        session = self.client.session

        session[CART_SESSION_KEY] = {
            self.item_id: 1,
        }

        session.save()

        self.session_key = session.session_key

        self.request = SimpleNamespace(
            user=self.customer,
            session=SessionStore(
                session_key=self.session_key
            ),
        )

    def get_state(self):

        return CartState.objects.get(
            session_id=self.session_key
        )

    def test_prepare_persists_authoritative_attempt(self):

        quote, attempt = prepare_checkout(
            self.request
        )

        state = self.get_state()

        self.assertEqual(
            state.checkout_attempt,
            {
                "reference": str(attempt.reference),
                "user_id": str(self.customer.pk),
                "quote_fingerprint": get_quote_fingerprint(
                    quote
                ),
                "issued_at": attempt.issued_at,
                "cart_revision": state.revision,
            },
        )

        self.assertEqual(attempt.reference.version, 4)
        self.assertEqual(state.revision, 0)
        self.assertEqual(state.cart, {self.item_id: 1})
        self.assertEqual(Order.objects.count(), 0)

    def test_repeated_preparation_reuses_reference(self):

        _, first = prepare_checkout(self.request)

        original = self.get_state()

        second_request = SimpleNamespace(
            user=self.customer,
            session=SessionStore(
                session_key=self.session_key
            ),
        )

        _, second = prepare_checkout(
            second_request
        )

        self.assertEqual(first, second)

        current = self.get_state()

        self.assertEqual(
            current.updated_at,
            original.updated_at,
        )

        self.assertEqual(
            current.checkout_attempt,
            original.checkout_attempt,
        )

        self.assertEqual(CartState.objects.count(), 1)

    def test_expired_attempt_is_replaced(self):

        with patch(
            "catalog.checkout_state.time",
            return_value=10000,
        ):

            _, first = prepare_checkout(
                self.request
            )

        with patch(
            "catalog.checkout_state.time",
            return_value=(
                10000 + CHECKOUT_ATTEMPT_TTL_SECONDS
            ),
        ):

            _, second = prepare_checkout(
                self.request
            )

        self.assertNotEqual(
            first.reference,
            second.reference,
        )

        self.assertEqual(
            self.get_state().revision,
            0,
        )

    def test_changed_cart_invalidates_previous_reference(self):

        _, first = prepare_checkout(self.request)

        mutate_cart(
            self.request,
            action=CART_ADD,
            item_id=self.item_id,
        )

        self.assertEqual(
            self.get_state().checkout_attempt,
            {},
        )

        _, second = prepare_checkout(self.request)

        self.assertNotEqual(
            first.reference,
            second.reference,
        )

        with initialized_cart_state(
            self.request
        ) as state:

            with self.assertRaises(CheckoutError):

                validate_state_checkout(
                    state,
                    str(first.reference),
                )

            quote, validated = validate_state_checkout(
                state,
                str(second.reference),
            )

            self.assertEqual(validated, second)
            self.assertEqual(quote["total_quantity"], 2)

    def test_cart_change_and_reversal_requires_new_reference(self):

        _, first = prepare_checkout(self.request)

        for quantity in (2, 1):

            mutate_cart(
                self.request,
                action=CART_UPDATE,
                item_id=self.item_id,
                quantity=quantity,
            )

        _, second = prepare_checkout(self.request)

        self.assertEqual(
            first.quote_fingerprint,
            second.quote_fingerprint,
        )

        self.assertNotEqual(
            first.reference,
            second.reference,
        )

        self.assertEqual(
            self.get_state().revision,
            2,
        )

    def test_price_change_requires_fresh_checkout_review(self):

        _, first = prepare_checkout(self.request)

        CatalogItem.objects.filter(
            pk=self.item.pk
        ).update(
            price="25.00",
        )

        with initialized_cart_state(
            self.request
        ) as state:

            with self.assertRaises(CheckoutError):

                validate_state_checkout(
                    state,
                    str(first.reference),
                )

        _, second = prepare_checkout(self.request)

        self.assertNotEqual(
            first.reference,
            second.reference,
        )

        self.assertNotEqual(
            first.quote_fingerprint,
            second.quote_fingerprint,
        )

    def test_invalid_and_mismatched_metadata_rejected(self):

        _, attempt = prepare_checkout(self.request)

        original = self.get_state().checkout_attempt

        cases = (
            {"cart_revision": 9},
            {"cart_revision": False},
            {"user_id": "999999999"},
            {"quote_fingerprint": "invalid"},
            {"issued_at": True},
            {"reference": "invalid"},
            {"unexpected": "metadata"},
        )

        for overrides in cases:

            with self.subTest(fields=tuple(overrides)):

                metadata = {
                    **original,
                    **overrides,
                }

                CartState.objects.filter(
                    session_id=self.session_key
                ).update(
                    checkout_attempt=metadata,
                )

                with initialized_cart_state(
                    self.request
                ) as state:

                    with self.assertRaises(CheckoutError):

                        validate_state_checkout(
                            state,
                            str(attempt.reference),
                        )

        self.assertEqual(Order.objects.count(), 0)

    def test_valid_authorization_does_not_consume_cart(self):

        _, attempt = prepare_checkout(self.request)

        original = self.get_state()

        with initialized_cart_state(
            self.request
        ) as state:

            quote, validated = validate_state_checkout(
                state,
                str(attempt.reference),
            )

            self.assertEqual(validated, attempt)
            self.assertEqual(quote["total_quantity"], 1)

        current = self.get_state()

        self.assertEqual(current.cart, original.cart)

        self.assertEqual(
            current.checkout_attempt,
            original.checkout_attempt,
        )

        self.assertEqual(
            current.revision,
            original.revision,
        )

        self.assertEqual(Order.objects.count(), 0)

    def test_expired_unused_reference_is_rejected(self):

        with patch(
            "catalog.checkout_state.time",
            return_value=10000,
        ):

            _, attempt = prepare_checkout(
                self.request
            )

        with patch(
            "catalog.checkout_state.time",
            return_value=(
                10000 + CHECKOUT_ATTEMPT_TTL_SECONDS
            ),
        ):

            with initialized_cart_state(
                self.request
            ) as state:

                with self.assertRaises(CheckoutError):

                    validate_state_checkout(
                        state,
                        str(attempt.reference),
                    )

        self.assertEqual(Order.objects.count(), 0)

        self.assertEqual(
            self.get_state().cart,
            {self.item_id: 1},
        )

    def test_empty_or_unavailable_cart_cannot_issue_reference(self):

        CartState.objects.create(
            session_id=self.session_key,
            user=self.customer,
            cart={},
        )

        with self.assertRaises(CheckoutError):

            prepare_checkout(self.request)

        self.assertEqual(
            self.get_state().checkout_attempt,
            {},
        )

        CartState.objects.filter(
            session_id=self.session_key
        ).update(
            cart={self.item_id: 1},
        )

        CatalogItem.objects.filter(
            pk=self.item.pk
        ).update(
            is_available=False,
        )

        with self.assertRaises(CheckoutError):

            prepare_checkout(self.request)

        self.assertEqual(
            self.get_state().checkout_attempt,
            {},
        )

    def test_separate_sessions_cannot_share_authorizations(self):

        _, first = prepare_checkout(self.request)

        second_client = Client()

        second_client.force_login(self.customer)

        second_session = second_client.session

        second_session[CART_SESSION_KEY] = {
            self.item_id: 1,
        }

        second_session.save()

        second_request = SimpleNamespace(
            user=self.customer,
            session=second_session,
        )

        _, second = prepare_checkout(second_request)

        self.assertNotEqual(
            first.reference,
            second.reference,
        )

        with initialized_cart_state(
            second_request
        ) as state:

            with self.assertRaises(CheckoutError):

                validate_state_checkout(
                    state,
                    str(first.reference),
                )

        self.assertEqual(CartState.objects.count(), 2)
        self.assertEqual(Order.objects.count(), 0)


    def complete_attempt(self, attempt, **overrides):

        options = {
            "payment_method": "cash",
            "delivery_methods": {
                self.item_id: "in_person",
            },
        }

        options.update(overrides)

        return complete_state_checkout(
            self.request,
            str(attempt.reference),
            **options,
        )

    def assert_cart_consumed(self, previous_revision):

        state = self.get_state()

        self.assertEqual(state.cart, {})
        self.assertEqual(state.checkout_attempt, {})

        self.assertEqual(
            state.revision,
            previous_revision + 1,
        )

    def assert_checkout_preserved(self, original):

        state = self.get_state()

        self.assertEqual(state.cart, original.cart)

        self.assertEqual(
            state.checkout_attempt,
            original.checkout_attempt,
        )

        self.assertEqual(
            state.revision,
            original.revision,
        )

        self.assertEqual(
            state.updated_at,
            original.updated_at,
        )

    def test_atomic_cash_checkout_consumes_cart(self):

        _, attempt = prepare_checkout(self.request)

        original = self.get_state()

        order, created = self.complete_attempt(attempt)

        self.assertTrue(created)
        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(OrderItem.objects.count(), 1)

        self.assertEqual(order.user_id, self.customer.pk)

        self.assertEqual(
            order.checkout_reference,
            attempt.reference,
        )

        self.assertEqual(
            order.total_amount,
            Decimal("15.00"),
        )

        self.assertEqual(
            order.status,
            Order.OrderStatus.PLACED,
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
            order.delivery_status,
            Order.DeliveryStatus.PENDING,
        )

        line = order.items.get()

        self.assertEqual(line.catalog_item_id, self.item.pk)
        self.assertEqual(line.quantity, 1)
        self.assertEqual(line.unit_price, Decimal("15.00"))
        self.assertEqual(line.delivery_method, "in_person")

        self.assert_cart_consumed(original.revision)

    def test_atomic_card_checkout_consumes_cart(self):

        _, attempt = prepare_checkout(self.request)

        original = self.get_state()

        order, created = self.complete_attempt(
            attempt,
            payment_method="card",
            card_scenario="approved",
        )

        self.assertTrue(created)

        self.assertEqual(
            order.payment_method,
            Order.PaymentMethod.CARD,
        )

        self.assertEqual(
            order.payment_status,
            Order.PaymentStatus.PAID,
        )

        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(OrderItem.objects.count(), 1)

        self.assert_cart_consumed(original.revision)

    def test_atomic_free_checkout_consumes_cart(self):

        CatalogItem.objects.filter(
            pk=self.item.pk
        ).update(
            price=Decimal("0.00"),
        )

        _, attempt = prepare_checkout(self.request)

        original = self.get_state()

        order, created = self.complete_attempt(
            attempt,
            payment_method="not_required",
        )

        self.assertTrue(created)

        self.assertEqual(
            order.total_amount,
            Decimal("0.00"),
        )

        self.assertEqual(
            order.payment_method,
            Order.PaymentMethod.NOT_REQUIRED,
        )

        self.assertEqual(
            order.payment_status,
            Order.PaymentStatus.NOT_REQUIRED,
        )

        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(OrderItem.objects.count(), 1)

        self.assert_cart_consumed(original.revision)

    def test_atomic_replay_preserves_new_cart_and_attempt(self):

        _, original_attempt = prepare_checkout(
            self.request
        )

        original_order, created = self.complete_attempt(
            original_attempt
        )

        self.assertTrue(created)

        replayed, created = self.complete_attempt(
            original_attempt
        )

        self.assertFalse(created)
        self.assertEqual(replayed.pk, original_order.pk)

        mutate_cart(
            self.request,
            action=CART_ADD,
            item_id=self.item_id,
        )

        _, new_attempt = prepare_checkout(self.request)

        self.assertNotEqual(
            original_attempt.reference,
            new_attempt.reference,
        )

        new_state = self.get_state()

        replayed, created = self.complete_attempt(
            original_attempt
        )

        self.assertFalse(created)
        self.assertEqual(replayed.pk, original_order.pk)

        self.assert_checkout_preserved(new_state)

        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(OrderItem.objects.count(), 1)

        new_order, created = self.complete_attempt(
            new_attempt
        )

        self.assertTrue(created)

        self.assertNotEqual(
            original_order.pk,
            new_order.pk,
        )

        self.assertEqual(Order.objects.count(), 2)
        self.assertEqual(OrderItem.objects.count(), 2)

        self.assert_cart_consumed(new_state.revision)

    def test_atomic_replay_rejects_another_customer(self):

        _, attempt = prepare_checkout(self.request)

        order, _ = self.complete_attempt(attempt)

        other_user = get_user_model().objects.create_user(
            username="atomic_checkout_other_customer",
        )

        other_client = Client()

        other_client.force_login(other_user)

        other_request = SimpleNamespace(
            user=other_user,
            session=other_client.session,
        )

        with self.assertRaises(CheckoutError):

            complete_state_checkout(
                other_request,
                str(attempt.reference),
                payment_method="cash",
                delivery_methods={
                    self.item_id: "in_person",
                },
            )

        self.assertEqual(Order.objects.count(), 1)

        order.refresh_from_db()

        self.assertEqual(order.user_id, self.customer.pk)

        self.assertFalse(
            CartState.objects.filter(
                user=other_user
            ).exists()
        )

    def test_atomic_checkout_rejects_stale_cart_reference(self):

        _, attempt = prepare_checkout(self.request)

        mutate_cart(
            self.request,
            action=CART_ADD,
            item_id=self.item_id,
        )

        current = self.get_state()

        with self.assertRaises(CheckoutError):

            self.complete_attempt(attempt)

        self.assertEqual(Order.objects.count(), 0)
        self.assertEqual(OrderItem.objects.count(), 0)

        self.assert_checkout_preserved(current)

    def test_atomic_checkout_rejects_changed_price(self):

        _, attempt = prepare_checkout(self.request)

        original = self.get_state()

        CatalogItem.objects.filter(
            pk=self.item.pk
        ).update(
            price=Decimal("99.00"),
        )

        with self.assertRaises(CheckoutError):

            self.complete_attempt(attempt)

        self.assertEqual(Order.objects.count(), 0)
        self.assertEqual(OrderItem.objects.count(), 0)

        self.assert_checkout_preserved(original)

    def test_atomic_checkout_rejects_invalid_payment_and_delivery(self):

        _, attempt = prepare_checkout(self.request)

        original = self.get_state()

        cases = (
            {
                "payment_method": "card",
                "card_scenario": "declined",
            },
            {
                "payment_method": "invalid",
            },
            {
                "payment_method": "cash",
                "card_scenario": "approved",
            },
            {
                "delivery_methods": {},
            },
            {
                "delivery_methods": {
                    self.item_id: "online",
                },
            },
        )

        for overrides in cases:

            with self.subTest(fields=tuple(overrides)):

                with self.assertRaises(CheckoutError):

                    self.complete_attempt(
                        attempt,
                        **overrides,
                    )

                self.assertEqual(Order.objects.count(), 0)
                self.assertEqual(OrderItem.objects.count(), 0)

                self.assert_checkout_preserved(original)

    def test_atomic_checkout_rolls_back_order_and_consumption(self):

        _, attempt = prepare_checkout(self.request)

        original = self.get_state()

        def consume_then_fail(state):

            # Confirm that persistence has actually occurred
            # before deliberately forcing the rollback.

            self.assertEqual(Order.objects.count(), 1)
            self.assertEqual(OrderItem.objects.count(), 1)

            _consume_checkout_cart(state)

            self.assert_cart_consumed(original.revision)

            raise RuntimeError(
                "Forced failure after cart consumption"
            )

        with patch(
            "catalog.checkout_state._consume_checkout_cart",
            side_effect=consume_then_fail,
        ):

            with self.assertRaisesRegex(
                RuntimeError,
                "Forced failure after cart consumption",
            ):

                self.complete_attempt(attempt)

        self.assertEqual(Order.objects.count(), 0)
        self.assertEqual(OrderItem.objects.count(), 0)

        self.assert_checkout_preserved(original)

        # The original authorization remains usable
        # following the unsuccessful transaction.

        order, created = self.complete_attempt(attempt)

        self.assertTrue(created)
        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(OrderItem.objects.count(), 1)

        self.assertEqual(
            order.checkout_reference,
            attempt.reference,
        )

        self.assert_cart_consumed(original.revision)

    def test_atomic_checkout_rejects_revoked_session(self):

        _, attempt = prepare_checkout(self.request)

        original = self.get_state()

        profile = UserProfile.objects.get(
            user=self.customer
        )

        UserProfile.objects.filter(
            pk=profile.pk
        ).update(
            session_generation=profile.session_generation + 1,
        )

        with self.assertRaises(CartStateAccessError):

            self.complete_attempt(attempt)

        self.assertEqual(Order.objects.count(), 0)
        self.assertEqual(OrderItem.objects.count(), 0)

        self.assert_checkout_preserved(original)


    def create_legacy_order(self, *, owner=None):

        order = Order.objects.create(
            user=owner or self.customer,
            status=Order.OrderStatus.PLACED,
            checkout_reference=uuid4(),
            total_amount=Decimal("15.00"),
            payment_method=Order.PaymentMethod.CASH,
            payment_status=Order.PaymentStatus.PENDING,
            delivery_method=Order.DeliveryMethod.IN_PERSON,
            delivery_status=Order.DeliveryStatus.PENDING,
        )

        OrderItem.objects.create(
            order=order,
            catalog_item=self.item,
            item_name=self.item.name,
            quantity=1,
            unit_price=Decimal("15.00"),
            delivery_method="in_person",
        )

        return order

    def seed_legacy_checkout(
        self,
        reference,
        *,
        quantity=1,
        issued_at=10000,
    ):

        session = SessionStore(
            session_key=self.session_key
        )

        session[CART_SESSION_KEY] = {
            self.item_id: quantity,
        }

        session[CHECKOUT_ATTEMPT_SESSION_KEY] = {
            "reference": str(reference),
            "user_id": str(self.customer.pk),
            "quote_fingerprint": "a" * 64,
            "issued_at": issued_at,
        }

        session.save()

    def test_legacy_committed_cart_is_not_resurrected(self):

        order = self.create_legacy_order()

        original = Order.objects.filter(
            pk=order.pk
        ).values().get()

        self.seed_legacy_checkout(
            order.checkout_reference
        )

        with initialized_cart_state(
            self.request
        ) as state:

            self.assertEqual(state.cart, {})
            self.assertEqual(state.checkout_attempt, {})
            self.assertEqual(state.revision, 0)

        self.assertEqual(self.get_state().cart, {})

        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(OrderItem.objects.count(), 1)

        self.assertEqual(
            Order.objects.filter(
                pk=order.pk
            ).values().get(),
            original,
        )

        with self.assertRaises(CheckoutError):

            prepare_checkout(self.request)

        self.assertEqual(Order.objects.count(), 1)

    def test_legacy_committed_expired_attempt_is_reconciled(self):

        order = self.create_legacy_order()

        self.seed_legacy_checkout(
            order.checkout_reference,
            issued_at=0,
        )

        with initialized_cart_state(
            self.request
        ) as state:

            self.assertEqual(state.cart, {})
            self.assertEqual(state.checkout_attempt, {})

        self.assertEqual(Order.objects.count(), 1)

    def test_legacy_mismatched_cart_is_preserved(self):

        order = self.create_legacy_order()

        self.seed_legacy_checkout(
            order.checkout_reference,
            quantity=2,
        )

        with initialized_cart_state(
            self.request
        ) as state:

            self.assertEqual(
                state.cart,
                {self.item_id: 2},
            )

            self.assertEqual(state.checkout_attempt, {})

        quote, attempt = prepare_checkout(self.request)

        self.assertNotEqual(
            attempt.reference,
            order.checkout_reference,
        )

        self.assertEqual(
            quote["total_amount"],
            Decimal("30.00"),
        )

        self.assertEqual(Order.objects.count(), 1)

    def test_legacy_unknown_reference_preserves_cart(self):

        reference = uuid4()

        self.seed_legacy_checkout(reference)

        with initialized_cart_state(
            self.request
        ) as state:

            self.assertEqual(
                state.cart,
                {self.item_id: 1},
            )

            self.assertEqual(state.checkout_attempt, {})

        _, attempt = prepare_checkout(self.request)

        self.assertNotEqual(
            attempt.reference,
            reference,
        )

        self.assertEqual(Order.objects.count(), 0)

    def test_legacy_foreign_order_cannot_consume_cart(self):

        other_user = get_user_model().objects.create_user(
            username="legacy_checkout_other_customer",
        )

        order = self.create_legacy_order(
            owner=other_user
        )

        self.seed_legacy_checkout(
            order.checkout_reference
        )

        with initialized_cart_state(
            self.request
        ) as state:

            self.assertEqual(
                state.cart,
                {self.item_id: 1},
            )

            self.assertEqual(state.checkout_attempt, {})

        order.refresh_from_db()

        self.assertEqual(
            order.user_id,
            other_user.pk,
        )

        self.assertEqual(Order.objects.count(), 1)


    def test_snapshot_does_not_display_committed_legacy_cart(self):

        order = self.create_legacy_order()

        self.seed_legacy_checkout(
            order.checkout_reference
        )

        snapshot = read_cart_snapshot(self.request)

        self.assertEqual(snapshot, {})
        self.assertFalse(CartState.objects.exists())

        persisted_session = SessionStore(
            session_key=self.session_key
        )

        self.assertEqual(
            persisted_session[CART_SESSION_KEY],
            {self.item_id: 1},
        )

        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(OrderItem.objects.count(), 1)
