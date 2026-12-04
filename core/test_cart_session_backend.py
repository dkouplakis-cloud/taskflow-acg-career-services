"""
Regression tests for protected session rotation.

The custom backend is enabled only for this test class.
"""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import (
    HASH_SESSION_KEY,
    get_user,
    get_user_model,
    update_session_auth_hash,
)
from django.contrib.sessions.exceptions import SessionInterrupted
from django.contrib.sessions.models import Session
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from catalog.cart import (
    CART_SESSION_KEY,
    CHECKOUT_ATTEMPT_SESSION_KEY,
)
from catalog.cart_state_services import read_cart_snapshot
from catalog.models import CartState

from .cart_session_backend import SessionStore
from .models import UserProfile


@override_settings(
    SESSION_ENGINE="core.cart_session_backend",
)
class CartSessionBackendTests(TestCase):

    @classmethod
    def setUpTestData(cls):

        User = get_user_model()

        cls.customer = User.objects.create_user(
            username="session_rotation_customer",
        )

        cls.other_customer = User.objects.create_user(
            username="session_rotation_other_customer",
        )

    def setUp(self):

        self.client = Client()
        self.client.force_login(self.customer)

        self.old_key = self.client.session.session_key

    def get_session(self):

        return SessionStore(
            session_key=self.old_key,
        )

    def seed_state(self, *, cart=None, revision=4):

        return CartState.objects.create(
            session_id=self.old_key,
            user=self.customer,
            cart={"42": 3} if cart is None else cart,
            checkout_attempt={
                "reference": "old-authorization",
            },
            revision=revision,
        )

    def seed_legacy(self, cart):

        session = self.get_session()

        session[CART_SESSION_KEY] = cart

        session[CHECKOUT_ATTEMPT_SESSION_KEY] = {
            "reference": "obsolete-reference",
        }

        session.save()

    def assert_rotated_state(
        self,
        session,
        *,
        cart,
        revision,
    ):

        self.assertNotEqual(
            session.session_key,
            self.old_key,
        )

        self.assertFalse(
            Session.objects.filter(
                session_key=self.old_key,
            ).exists()
        )

        self.assertFalse(
            CartState.objects.filter(
                session_id=self.old_key,
            ).exists()
        )

        state = CartState.objects.get(
            session_id=session.session_key,
        )

        self.assertEqual(state.user_id, self.customer.pk)
        self.assertEqual(state.cart, cart)
        self.assertEqual(state.revision, revision)
        self.assertEqual(state.checkout_attempt, {})

        persisted = Session.objects.get(
            session_key=session.session_key,
        ).get_decoded()

        for key in (
            CART_SESSION_KEY,
            CHECKOUT_ATTEMPT_SESSION_KEY,
        ):

            self.assertNotIn(key, session)
            self.assertNotIn(key, persisted)

    def test_rotation_preserves_latest_authoritative_cart(self):

        self.seed_legacy({"42": 8})
        self.seed_state(cart={"42": 2})

        session = self.get_session()

        # Cache the obsolete session payload.
        self.assertEqual(
            session[CART_SESSION_KEY],
            {"42": 8},
        )

        # A separate operation changes the authoritative cart.
        CartState.objects.filter(
            session_id=self.old_key,
        ).update(
            cart={"42": 5},
            revision=5,
        )

        session.cycle_key()

        self.assert_rotated_state(
            session,
            cart={"42": 5},
            revision=6,
        )

    def test_rotation_does_not_resurrect_consumed_cart(self):

        self.seed_legacy({"42": 8})
        self.seed_state(cart={}, revision=9)

        session = self.get_session()

        session.cycle_key()

        self.assert_rotated_state(
            session,
            cart={},
            revision=10,
        )

        request = SimpleNamespace(
            user=self.customer,
            session=session,
        )

        self.assertEqual(
            read_cart_snapshot(request),
            {},
        )

    def test_rotation_imports_valid_legacy_cart(self):

        self.seed_legacy({
            "42": 2,
            "invalid": 5,
            "43": True,
        })

        session = self.get_session()

        session.cycle_key()

        self.assert_rotated_state(
            session,
            cart={"42": 2},
            revision=0,
        )

    def test_rotation_preserves_non_cart_session_data(self):

        self.seed_state()

        session = self.get_session()

        session["test_preference"] = "retained"

        session.cycle_key()

        self.assertEqual(
            session["test_preference"],
            "retained",
        )

        self.assert_rotated_state(
            session,
            cart={"42": 3},
            revision=5,
        )

    def test_rotation_rolls_back_after_transfer_failure(self):

        self.seed_state()
        self.seed_legacy({"42": 8})

        session = self.get_session()

        original_payload = dict(session)

        original_state = CartState.objects.filter(
            session_id=self.old_key,
        ).values().get()

        original_session_count = Session.objects.count()

        with patch(
            "catalog.models.CartState.objects.create",
            side_effect=RuntimeError(
                "Forced cart transfer failure"
            ),
        ):

            with self.assertRaisesRegex(
                RuntimeError,
                "Forced cart transfer failure",
            ):
                session.cycle_key()

        self.assertEqual(session.session_key, self.old_key)

        self.assertEqual(
            dict(session),
            original_payload,
        )

        self.assertEqual(
            Session.objects.count(),
            original_session_count,
        )

        self.assertEqual(
            CartState.objects.filter(
                session_id=self.old_key,
            ).values().get(),
            original_state,
        )

    def test_rotation_rejects_revoked_session(self):

        self.seed_state()

        session = self.get_session()

        # Load the session before revoking its generation.
        dict(session)

        profile = UserProfile.objects.get(
            user=self.customer,
        )

        UserProfile.objects.filter(
            pk=profile.pk,
        ).update(
            session_generation=profile.session_generation + 1,
        )

        with self.assertRaises(SessionInterrupted):
            session.cycle_key()

        self.assertEqual(session.session_key, self.old_key)

        self.assertEqual(
            CartState.objects.get(
                session_id=self.old_key,
            ).cart,
            {"42": 3},
        )

    def test_rotation_rejects_deleted_cached_session(self):

        self.seed_state()

        session = self.get_session()

        dict(session)

        Session.objects.filter(
            session_key=self.old_key,
        ).delete()

        original_session_count = Session.objects.count()

        with self.assertRaises(SessionInterrupted):
            session.cycle_key()

        self.assertEqual(
            Session.objects.count(),
            original_session_count,
        )

        self.assertFalse(CartState.objects.exists())

    def test_password_change_rotation_preserves_cart(self):

        self.seed_state()

        session = self.get_session()

        request = SimpleNamespace(
            user=self.customer,
            session=session,
        )

        # A legitimate password change changes the account
        # hash before Django rotates the current session.
        self.customer.set_password(
            "Isolated-test-password-2026!"
        )
        self.customer.save(update_fields=["password"])

        update_session_auth_hash(
            request,
            self.customer,
        )

        session.save()

        self.assert_rotated_state(
            session,
            cart={"42": 3},
            revision=5,
        )

        self.assertEqual(
            get_user(request).pk,
            self.customer.pk,
        )

        self.assertEqual(
            read_cart_snapshot(request),
            {"42": 3},
        )

    def test_logout_deletes_session_owned_cart(self):

        self.seed_state()

        self.client.logout()

        self.assertFalse(
            Session.objects.filter(
                session_key=self.old_key,
            ).exists()
        )

        self.assertFalse(
            CartState.objects.filter(
                user=self.customer,
            ).exists()
        )

    def test_account_switch_never_transfers_previous_cart(self):

        self.seed_state()
        self.seed_legacy({"42": 8})

        self.client.force_login(
            self.other_customer,
        )

        session = self.client.session

        self.assertNotEqual(
            session.session_key,
            self.old_key,
        )

        self.assertFalse(
            CartState.objects.filter(
                session_id=self.old_key,
            ).exists()
        )

        request = SimpleNamespace(
            user=self.other_customer,
            session=session,
        )

        self.assertEqual(
            read_cart_snapshot(request),
            {},
        )

        self.assertNotIn(CART_SESSION_KEY, session)
        self.assertNotIn(
            CHECKOUT_ATTEMPT_SESSION_KEY,
            session,
        )


    def test_fallback_authentication_rotation_during_http_request(self):

        self.seed_state(cart={"42": 3})
        self.seed_legacy({"42": 8})

        previous_secret = settings.SECRET_KEY

        with self.settings(
            SECRET_KEY="isolated-new-secret-for-rotation-test",
            SECRET_KEY_FALLBACKS=[previous_secret],
        ):

            response = self.client.get(
                reverse("catalog:cart")
            )

            self.assertEqual(
                response.status_code,
                200,
            )

            session = self.client.session

            self.assert_rotated_state(
                session,
                cart={"42": 3},
                revision=5,
            )

            persisted = Session.objects.get(
                session_key=session.session_key,
            ).get_decoded()

            customer = get_user_model().objects.get(
                pk=self.customer.pk,
            )

            self.assertEqual(
                persisted[HASH_SESSION_KEY],
                customer.get_session_auth_hash(),
            )

            rotated_key = session.session_key

            response = self.client.get(
                reverse("catalog:list")
            )

            self.assertContains(
                response,
                'aria-label="My Cart, 3 items"',
            )

            self.assertEqual(
                self.client.session.session_key,
                rotated_key,
            )

    def test_expired_session_cannot_transfer_cart(self):

        self.seed_state()

        session = self.get_session()

        # Cache the session before expiring its database row.
        dict(session)

        Session.objects.filter(
            session_key=self.old_key,
        ).update(
            expire_date=(
                timezone.now() - timedelta(seconds=1)
            ),
        )

        original_count = Session.objects.count()

        with self.assertRaises(SessionInterrupted):
            session.cycle_key()

        self.assertEqual(
            Session.objects.count(),
            original_count,
        )

        self.assertEqual(
            session.session_key,
            self.old_key,
        )

        SessionStore.clear_expired()

        self.assertFalse(
            Session.objects.filter(
                session_key=self.old_key,
            ).exists()
        )

        self.assertFalse(
            CartState.objects.filter(
                session_id=self.old_key,
            ).exists()
        )

    def test_anonymous_login_does_not_inherit_legacy_cart(self):

        anonymous_client = Client()

        session = anonymous_client.session

        anonymous_key = session.session_key

        session[CART_SESSION_KEY] = {"42": 8}

        session[CHECKOUT_ATTEMPT_SESSION_KEY] = {
            "reference": "obsolete-anonymous-reference",
        }

        session["test_preference"] = "retained"

        session.save()

        anonymous_client.force_login(
            self.other_customer,
        )

        session = anonymous_client.session

        self.assertNotEqual(
            session.session_key,
            anonymous_key,
        )

        self.assertFalse(
            Session.objects.filter(
                session_key=anonymous_key,
            ).exists()
        )

        self.assertNotIn(CART_SESSION_KEY, session)

        self.assertNotIn(
            CHECKOUT_ATTEMPT_SESSION_KEY,
            session,
        )

        self.assertEqual(
            session["test_preference"],
            "retained",
        )

        request = SimpleNamespace(
            user=self.other_customer,
            session=session,
        )

        self.assertEqual(
            read_cart_snapshot(request),
            {},
        )

    def test_invalid_authentication_hash_does_not_transfer_cart(self):

        self.seed_state()
        self.seed_legacy({"42": 8})

        session = self.get_session()

        session[HASH_SESSION_KEY] = (
            "invalid-test-authentication-hash"
        )

        session.save()

        response = self.client.get(
            reverse("catalog:cart")
        )

        self.assertEqual(
            response.status_code,
            302,
        )

        self.assertFalse(
            Session.objects.filter(
                session_key=self.old_key,
            ).exists()
        )

        self.assertFalse(
            CartState.objects.filter(
                user=self.customer,
            ).exists()
        )

        self.assertNotIn(
            CART_SESSION_KEY,
            self.client.session,
        )
