"""
Security regression tests for session carts and cart endpoints.
"""

from decimal import Decimal
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from .cart import (
    CART_SESSION_KEY,
    MAX_DISTINCT_CHECKOUT_ITEMS,
    MAX_ITEM_ID,
    MAX_QUANTITY_PER_ITEM,
    is_valid_cart_item_id,
    load_cart,
)
from .models import Category, CatalogItem


class CartValidationTests(SimpleTestCase):

    def make_request(self, cart):
        return SimpleNamespace(
            session={CART_SESSION_KEY: cart}
        )

    def test_accepts_valid_identifier_boundaries(self):
        for identifier in ("1", "42", str(MAX_ITEM_ID)):
            with self.subTest(identifier=identifier):
                self.assertTrue(
                    is_valid_cart_item_id(identifier)
                )

    def test_rejects_malformed_identifiers(self):
        identifiers = [
            "",
            "0",
            "-1",
            "+1",
            "01",
            "1.5",
            "1e2",
            " 1",
            "1 ",
            "1\n",
            "\u0661",
            "\uff11",
            str(MAX_ITEM_ID + 1),
            "9" * 10000,
            "1 OR 1=1",
            1,
            True,
            None,
        ]

        for identifier in identifiers:
            with self.subTest(
                identifier=repr(identifier)[:80]
            ):
                self.assertFalse(
                    is_valid_cart_item_id(identifier)
                )

    def test_invalid_session_cart_structures(self):
        for cart in (None, [], (), "invalid", 123, True):
            with self.subTest(cart=cart):
                self.assertEqual(
                    load_cart(self.make_request(cart)),
                    {},
                )

    def test_filters_invalid_session_identifiers(self):
        cart = {
            "42": 2,
            "0": 1,
            "01": 1,
            "-1": 1,
            "\u0661": 1,
            str(MAX_ITEM_ID + 1): 1,
            "9" * 10000: 1,
            "1 OR 1=1": 1,
        }

        self.assertEqual(
            load_cart(self.make_request(cart)),
            {"42": 2},
        )

    def test_filters_invalid_session_quantities(self):
        invalid_quantities = [
            0,
            -1,
            MAX_QUANTITY_PER_ITEM + 1,
            True,
            False,
            "1",
            1.0,
            1.5,
            None,
            [],
            {},
        ]

        for quantity in invalid_quantities:
            with self.subTest(quantity=quantity):
                self.assertEqual(
                    load_cart(
                        self.make_request({"42": quantity})
                    ),
                    {},
                )

    def test_preserves_valid_oversized_cart(self):
        cart = {
            str(number): 1
            for number in range(
                1,
                MAX_DISTINCT_CHECKOUT_ITEMS + 2,
            )
        }

        self.assertEqual(
            load_cart(self.make_request(cart)),
            cart,
        )

    def test_loaded_cart_is_an_independent_copy(self):
        request = self.make_request({"42": 1})

        loaded = load_cart(request)
        loaded["42"] = 5

        self.assertEqual(
            request.session[CART_SESSION_KEY],
            {"42": 1},
        )


class CartEndpointSecurityTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(
            username="cart_security_student",
            password="CartSecurityTest!2026",
        )

        cls.category = Category.objects.create(
            name="Cart Security Services",
            slug="cart-security-services",
            is_active=True,
        )

        cls.service = CatalogItem.objects.create(
            name="Cart Security Test Service",
            slug="cart-security-test-service",
            description="Cart security regression fixture.",
            category=cls.category,
            image="catalog/items/cart-security-test.jpg",
            price=Decimal("15.00"),
            is_active=True,
            is_available=True,
        )

    def setUp(self):
        self.client.force_login(self.user)

        self.item_id = str(self.service.pk)

        self.add_url = reverse(
            "catalog:add_to_cart",
            kwargs={"slug": self.service.slug},
        )

        self.remove_url = reverse(
            "catalog:remove_from_cart",
            kwargs={"slug": self.service.slug},
        )

    def set_cart(self, cart):
        session = self.client.session
        session[CART_SESSION_KEY] = cart
        session.save()

    def get_cart(self):
        from .models import CartState

        state = CartState.objects.filter(
            session_id=self.client.session.session_key,
            user=self.user,
        ).first()

        if state is not None:
            return state.cart

        # An unsuccessful first mutation can roll back
        # initialization, leaving only the legacy fixture.
        return self.client.session.get(CART_SESSION_KEY, {})

    def get_cart_state(self):
        from .models import CartState

        return CartState.objects.get(
            session_id=self.client.session.session_key,
            user=self.user,
        )

    def make_cart(self, size):
        cart = {}
        number = 100000

        while len(cart) < size:
            identifier = str(number)

            if identifier != self.item_id:
                cart[identifier] = 1

            number += 1

        return cart

    def test_can_add_service_below_distinct_limit(self):
        cart = self.make_cart(
            MAX_DISTINCT_CHECKOUT_ITEMS - 1
        )

        self.set_cart(cart)

        response = self.client.post(self.add_url)

        self.assertEqual(response.status_code, 302)

        updated = self.get_cart()

        self.assertEqual(
            len(updated),
            MAX_DISTINCT_CHECKOUT_ITEMS,
        )

        self.assertEqual(updated[self.item_id], 1)

    def test_rejects_new_service_at_distinct_limit(self):
        cart = self.make_cart(
            MAX_DISTINCT_CHECKOUT_ITEMS
        )

        self.set_cart(cart)

        response = self.client.post(self.add_url)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.get_cart(), cart)
        self.assertNotIn(self.item_id, self.get_cart())

    def test_existing_service_can_increment_at_limit(self):
        cart = self.make_cart(
            MAX_DISTINCT_CHECKOUT_ITEMS - 1
        )

        cart[self.item_id] = 1

        self.set_cart(cart)

        response = self.client.post(self.add_url)

        self.assertEqual(response.status_code, 302)

        updated = self.get_cart()

        self.assertEqual(
            len(updated),
            MAX_DISTINCT_CHECKOUT_ITEMS,
        )

        self.assertEqual(updated[self.item_id], 2)

    def test_rejects_quantity_above_item_limit(self):
        cart = {
            self.item_id: MAX_QUANTITY_PER_ITEM,
        }

        self.set_cart(cart)

        response = self.client.post(self.add_url)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.get_cart(), cart)

    def test_can_remove_service_from_oversized_cart(self):
        cart = self.make_cart(
            MAX_DISTINCT_CHECKOUT_ITEMS
        )

        cart[self.item_id] = 1

        self.set_cart(cart)

        response = self.client.post(self.remove_url)

        self.assertEqual(response.status_code, 302)

        updated = self.get_cart()

        self.assertNotIn(self.item_id, updated)

        self.assertEqual(
            len(updated),
            MAX_DISTINCT_CHECKOUT_ITEMS,
        )

    def test_cart_page_handles_malformed_session(self):
        self.set_cart({
            self.item_id: 2,
            "9" * 10000: 1,
            str(MAX_ITEM_ID + 1): 1,
            "1 OR 1=1": 1,
        })

        response = self.client.get(
            reverse("catalog:cart")
        )

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            response.context["total_quantity"],
            2,
        )

        self.assertEqual(
            response.context["total_amount"],
            Decimal("30.00"),
        )

        self.assertEqual(
            len(response.context["cart_lines"]),
            1,
        )


    def make_existing_service_cart(self, size):
        additional_services = [
            CatalogItem(
                name=f"Cart Limit Service {index}",
                slug=f"cart-limit-service-{index}",
                description="Cart limit regression fixture.",
                category=self.category,
                image="catalog/items/cart-security-test.jpg",
                price=Decimal("1.00"),
                is_active=True,
                is_available=True,
            )
            for index in range(size - 1)
        ]

        CatalogItem.objects.bulk_create(additional_services)

        return {
            str(item_id): 1
            for item_id in CatalogItem.objects.filter(
                category=self.category
            ).values_list("pk", flat=True)
        }

    def test_cart_page_blocks_oversized_valid_cart(self):
        cart = self.make_existing_service_cart(
            MAX_DISTINCT_CHECKOUT_ITEMS + 1
        )

        self.assertEqual(
            len(cart),
            MAX_DISTINCT_CHECKOUT_ITEMS + 1,
        )

        self.set_cart(cart)

        response = self.client.get(
            reverse("catalog:cart")
        )

        self.assertEqual(response.status_code, 200)

        self.assertFalse(
            response.context["has_unavailable_items"]
        )

        self.assertTrue(
            response.context["cart_limit_exceeded"]
        )

        self.assertTrue(
            response.context["checkout_blocked"]
        )

        self.assertContains(
            response,
            "Your cart exceeds the maximum of",
        )

        self.assertContains(
            response,
            'aria-describedby="cart-checkout-warning"',
        )

        self.assertEqual(self.get_cart(), cart)

    def test_cart_page_allows_exact_distinct_limit(self):
        cart = self.make_existing_service_cart(
            MAX_DISTINCT_CHECKOUT_ITEMS
        )

        self.assertEqual(
            len(cart),
            MAX_DISTINCT_CHECKOUT_ITEMS,
        )

        self.set_cart(cart)

        response = self.client.get(
            reverse("catalog:cart")
        )

        self.assertEqual(response.status_code, 200)

        self.assertFalse(
            response.context["cart_limit_exceeded"]
        )

        self.assertFalse(
            response.context["checkout_blocked"]
        )

        self.assertNotContains(
            response,
            'id="cart-checkout-warning"',
        )

    def test_cart_page_preserves_unavailable_service_block(self):
        CatalogItem.objects.filter(
            pk=self.service.pk
        ).update(is_available=False)

        self.set_cart({
            self.item_id: 1,
        })

        response = self.client.get(
            reverse("catalog:cart")
        )

        self.assertEqual(response.status_code, 200)

        self.assertTrue(
            response.context["has_unavailable_items"]
        )

        self.assertFalse(
            response.context["cart_limit_exceeded"]
        )

        self.assertTrue(
            response.context["checkout_blocked"]
        )

        self.assertContains(
            response,
            "Checkout is currently unavailable because",
        )

        self.assertContains(
            response,
            'aria-describedby="cart-checkout-warning"',
        )


    def prepare_reviewed_cart(self, quantity=1):
        from .checkout_state import prepare_checkout

        self.set_cart({self.item_id: quantity})

        request = SimpleNamespace(
            user=self.user,
            session=self.client.session,
        )

        _, attempt = prepare_checkout(request)

        return attempt

    def test_successful_add_invalidates_checkout_attempt(self):
        self.prepare_reviewed_cart()

        before = self.get_cart_state()

        response = self.client.post(self.add_url)

        self.assertEqual(response.status_code, 302)

        after = self.get_cart_state()

        self.assertEqual(after.cart[self.item_id], 2)
        self.assertEqual(after.checkout_attempt, {})
        self.assertEqual(after.revision, before.revision + 1)

    def test_successful_removal_invalidates_checkout_attempt(self):
        self.prepare_reviewed_cart()

        before = self.get_cart_state()

        response = self.client.post(self.remove_url)

        self.assertEqual(response.status_code, 302)

        after = self.get_cart_state()

        self.assertNotIn(self.item_id, after.cart)
        self.assertEqual(after.checkout_attempt, {})
        self.assertEqual(after.revision, before.revision + 1)

    def test_rejected_add_preserves_checkout_attempt(self):
        attempt = self.prepare_reviewed_cart(
            quantity=MAX_QUANTITY_PER_ITEM,
        )

        before = self.get_cart_state()

        response = self.client.post(self.add_url)

        self.assertEqual(response.status_code, 302)

        after = self.get_cart_state()

        self.assertEqual(
            after.cart[self.item_id],
            MAX_QUANTITY_PER_ITEM,
        )

        self.assertEqual(
            after.checkout_attempt["reference"],
            str(attempt.reference),
        )

        self.assertEqual(after.cart, before.cart)
        self.assertEqual(
            after.checkout_attempt,
            before.checkout_attempt,
        )
        self.assertEqual(after.revision, before.revision)
        self.assertEqual(after.updated_at, before.updated_at)

    def test_saving_unchanged_cart_preserves_checkout_attempt(self):
        from .cart_state_services import CART_UPDATE, mutate_cart

        attempt = self.prepare_reviewed_cart()

        before = self.get_cart_state()

        request = SimpleNamespace(
            user=self.user,
            session=self.client.session,
        )

        result = mutate_cart(
            request,
            action=CART_UPDATE,
            item_id=self.item_id,
            quantity=1,
        )

        after = self.get_cart_state()

        self.assertFalse(result.changed)

        self.assertEqual(
            after.checkout_attempt["reference"],
            str(attempt.reference),
        )

        self.assertEqual(after.cart, before.cart)
        self.assertEqual(
            after.checkout_attempt,
            before.checkout_attempt,
        )
        self.assertEqual(after.revision, before.revision)
        self.assertEqual(after.updated_at, before.updated_at)
