"""
Regression tests for authenticated shopping cart navigation.
"""

from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.test import TestCase
from django.urls import reverse

from .cart import CART_SESSION_KEY
from .context_processors import cart_navigation
from .models import CartState


class CartNavigationContextTests(TestCase):

    def make_request(self, cart, *, active=True):
        user = get_user_model().objects.create_user(
            username="navigation_context_customer",
        )

        self.client.force_login(user)

        session = self.client.session
        session[CART_SESSION_KEY] = cart
        session.save()

        user.is_active = active

        return SimpleNamespace(
            user=user,
            session=session,
        )

    def test_anonymous_cart_count_is_zero(self):
        request = SimpleNamespace(
            user=AnonymousUser(),
            session={CART_SESSION_KEY: {"42": 3}},
        )

        self.assertEqual(
            cart_navigation(request),
            {"navigation_cart_count": 0},
        )

    def test_empty_cart_count_is_zero(self):
        request = self.make_request({})

        self.assertEqual(
            cart_navigation(request),
            {"navigation_cart_count": 0},
        )

    def test_counter_uses_total_quantity(self):
        request = self.make_request({
            "42": 3,
            "43": 2,
        })

        self.assertEqual(
            cart_navigation(request),
            {"navigation_cart_count": 5},
        )

    def test_counter_ignores_invalid_session_values(self):
        request = self.make_request({
            "42": 3,
            "invalid": 5,
            "43": True,
            "44": 100,
            "45": -1,
        })

        self.assertEqual(
            cart_navigation(request),
            {"navigation_cart_count": 3},
        )

    def test_inactive_account_cart_count_is_zero(self):
        request = self.make_request(
            {"42": 3},
            active=False,
        )

        self.assertEqual(
            cart_navigation(request),
            {"navigation_cart_count": 0},
        )

    def test_counter_does_not_modify_session(self):
        request = self.make_request({
            "42": 3,
            "invalid": 5,
        })

        original_cart = request.session[
            CART_SESSION_KEY
        ].copy()

        cart_navigation(request)

        self.assertEqual(
            request.session[CART_SESSION_KEY],
            original_cart,
        )

    def test_missing_session_is_handled(self):
        request = SimpleNamespace(
            user=SimpleNamespace(
                is_authenticated=True,
                is_active=True,
            ),
        )

        self.assertEqual(
            cart_navigation(request),
            {"navigation_cart_count": 0},
        )


class CartNavigationHTMLTests(TestCase):

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="cart_navigation_student",
        )

    def test_anonymous_users_have_no_cart_navigation(self):
        response = self.client.get(
            reverse("catalog:list")
        )

        self.assertEqual(response.status_code, 200)

        self.assertNotContains(
            response,
            'class="nav-cart-link"',
        )

    def test_authenticated_cart_navigation_is_visible(self):
        self.client.force_login(self.user)

        response = self.client.get(
            reverse("catalog:list")
        )

        self.assertEqual(response.status_code, 200)

        self.assertContains(
            response,
            'class="nav-cart-link"',
        )

        self.assertContains(
            response,
            'aria-label="My Cart, 0 items"',
        )

        self.assertContains(
            response,
            f'href="{reverse("catalog:cart")}"',
        )

    def test_cart_navigation_displays_current_quantity(self):
        self.client.force_login(self.user)

        session = self.client.session
        session[CART_SESSION_KEY] = {
            "42": 2,
            "43": 3,
        }
        session.save()

        response = self.client.get(
            reverse("catalog:list")
        )

        self.assertContains(
            response,
            'aria-label="My Cart, 5 items"',
        )

        # Authoritative state must take precedence over
        # the unchanged legacy cart containing five items.
        CartState.objects.create(
            session_id=self.client.session.session_key,
            user=self.user,
            cart={"42": 1},
            revision=1,
        )

        response = self.client.get(
            reverse("catalog:list")
        )

        self.assertContains(
            response,
            'aria-label="My Cart, 1 item"',
        )

    def test_account_menu_contains_order_history_link(self):
        self.client.force_login(self.user)

        response = self.client.get(
            reverse("catalog:list")
        )

        self.assertContains(
            response,
            f'href="{reverse("catalog:order_history")}"',
        )

        self.assertContains(
            response,
            "My Orders",
        )
