"""
Security regression tests for authoritative cart access.

All database modifications occur exclusively within
Django's isolated test database.
"""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import (
    BACKEND_SESSION_KEY,
    HASH_SESSION_KEY,
    SESSION_KEY,
    get_user_model,
)
from django.contrib.auth.models import AnonymousUser
from django.contrib.sessions.backends.db import SessionStore
from django.contrib.sessions.models import Session
from django.test import Client, TestCase
from django.utils import timezone

from core.account_identity import AccountIdentityBusyError
from core.models import UserProfile
from core.session_security import SESSION_GENERATION_KEY

from .cart import (
    CART_SESSION_KEY,
    CHECKOUT_ATTEMPT_SESSION_KEY,
    MAX_DISTINCT_CHECKOUT_ITEMS,
    MAX_QUANTITY_PER_ITEM,
)
from .cart_state_services import (
    CART_ADD,
    CART_UPDATE,
    CART_REMOVE,
    CART_REMOVE_MISSING,
    CartMutationError,
    CartStateAccessError,
    CartStateBusyError,
    initialized_cart_state,
    locked_cart_session,
    mutate_cart,
    read_cart_snapshot,
)
from .models import CartState, CatalogItem, Category


class CartStateAccessTests(TestCase):

    @classmethod
    def setUpTestData(cls):

        User = get_user_model()

        cls.customer = User.objects.create_user(
            username="cart_state_customer",
        )

        cls.other_customer = User.objects.create_user(
            username="cart_state_other_customer",
        )

    def setUp(self):

        self.client = Client()

        self.client.force_login(self.customer)

        self.session_key = (
            self.client.session.session_key
        )

        self.request = SimpleNamespace(
            user=self.customer,
            session=self.client.session,
        )

    def update_persisted_session(self, **changes):

        session = SessionStore(
            session_key=self.session_key
        )

        session.update(changes)

        session.save()

    def create_state(self, **overrides):

        values = {
            "session_id": self.session_key,
            "user": self.customer,
            "cart": {"42": 2},
            "checkout_attempt": {},
            "revision": 0,
        }

        values.update(overrides)

        return CartState.objects.create(**values)

    def assert_access_rejected(self, request=None):

        with self.assertRaises(CartStateAccessError):

            with locked_cart_session(
                request or self.request
            ):

                self.fail(
                    "Unauthorized cart access was granted."
                )

    def test_reads_persisted_cart_not_cached_request_cart(self):

        self.update_persisted_session(
            **{
                CART_SESSION_KEY: {"42": 1},
            }
        )

        request = SimpleNamespace(
            user=self.customer,
            session=SessionStore(
                session_key=self.session_key
            ),
        )

        # Force the request to cache the old session.

        self.assertEqual(
            request.session.get(CART_SESSION_KEY),
            {"42": 1},
        )

        self.update_persisted_session(
            **{
                CART_SESSION_KEY: {
                    "42": 3,
                    "invalid": 2,
                    "43": True,
                    "44": 11,
                    "45": 0,
                    "46": "2",
                    "47": 1,
                },
                CHECKOUT_ATTEMPT_SESSION_KEY: {
                    "reference": "legacy-reference",
                    "user_id": str(self.customer.pk),
                    "unexpected": "must-not-be-imported",
                },
            }
        )

        with locked_cart_session(request) as access:

            self.assertEqual(
                access.user_id,
                self.customer.pk,
            )

            self.assertEqual(
                access.session_key,
                self.session_key,
            )

            self.assertIsNone(access.state)

            self.assertEqual(
                access.legacy_cart,
                {"42": 3, "47": 1},
            )

            self.assertEqual(
                access.legacy_attempt,
                {
                    "reference": "legacy-reference",
                    "user_id": str(self.customer.pk),
                },
            )

        self.assertEqual(
            request.session.get(CART_SESSION_KEY),
            {"42": 1},
        )

        self.assertFalse(
            CartState.objects.exists()
        )

    def test_access_does_not_initialize_missing_state(self):

        with locked_cart_session(
            self.request
        ) as access:

            self.assertIsNone(access.state)

            self.assertEqual(
                access.legacy_cart,
                {},
            )

        self.assertFalse(
            CartState.objects.exists()
        )

    def test_existing_state_overrides_legacy_session_data(self):

        state = self.create_state(
            cart={},
            checkout_attempt={},
            revision=7,
        )

        self.update_persisted_session(
            **{
                CART_SESSION_KEY: {"42": 5},
                CHECKOUT_ATTEMPT_SESSION_KEY: {
                    "reference": "stale-reference",
                },
            }
        )

        with locked_cart_session(
            self.request
        ) as access:

            self.assertEqual(
                access.state.pk,
                state.pk,
            )

            self.assertEqual(
                access.state.cart,
                {},
            )

            self.assertEqual(
                access.state.revision,
                7,
            )

            self.assertEqual(
                access.legacy_cart,
                {},
            )

            self.assertEqual(
                access.legacy_attempt,
                {},
            )

        state.refresh_from_db()

        self.assertEqual(state.cart, {})
        self.assertEqual(state.revision, 7)

    def test_mismatched_cart_owner_is_rejected(self):

        state = self.create_state(
            user=self.other_customer,
        )

        self.assert_access_rejected()

        state.refresh_from_db()

        self.assertEqual(
            state.user_id,
            self.other_customer.pk,
        )

        self.assertEqual(
            state.cart,
            {"42": 2},
        )

    def test_anonymous_request_is_rejected(self):

        request = SimpleNamespace(
            user=AnonymousUser(),
            session=self.request.session,
        )

        self.assert_access_rejected(request)

    def test_missing_session_key_is_rejected(self):

        request = SimpleNamespace(
            user=self.customer,
            session=SessionStore(),
        )

        self.assert_access_rejected(request)

    def test_deleted_session_is_rejected(self):

        Session.objects.filter(
            session_key=self.session_key
        ).delete()

        self.assert_access_rejected()

        self.assertFalse(
            CartState.objects.exists()
        )

    def test_expired_session_is_rejected(self):

        Session.objects.filter(
            session_key=self.session_key
        ).update(
            expire_date=(
                timezone.now()
                - timedelta(seconds=1)
            )
        )

        self.assert_access_rejected()

    def test_session_owner_mismatch_is_rejected(self):

        other_client = Client()

        other_client.force_login(
            self.other_customer
        )

        request = SimpleNamespace(
            user=self.customer,
            session=other_client.session,
        )

        self.assert_access_rejected(request)

    def test_inactive_persisted_account_is_rejected(self):

        get_user_model().objects.filter(
            pk=self.customer.pk
        ).update(
            is_active=False
        )

        # The request still contains the original user object.

        self.assert_access_rejected()

    def test_invalid_authentication_hash_is_rejected(self):

        self.update_persisted_session(
            **{
                HASH_SESSION_KEY: "invalid-authentication-hash",
            }
        )

        self.assert_access_rejected()

    def test_invalid_authentication_backend_is_rejected(self):

        self.update_persisted_session(
            **{
                BACKEND_SESSION_KEY: "invalid.backend",
            }
        )

        self.assert_access_rejected()

    def test_malformed_session_generation_is_rejected(self):

        for value in (None, True, 0, -1, "1"):

            with self.subTest(generation=value):

                self.update_persisted_session(
                    **{
                        SESSION_GENERATION_KEY: value,
                    }
                )

                self.assert_access_rejected()

    def test_revoked_session_generation_is_rejected(self):

        profile = UserProfile.objects.get(
            user=self.customer
        )

        UserProfile.objects.filter(
            pk=profile.pk
        ).update(
            session_generation=(
                profile.session_generation + 1
            )
        )

        self.assert_access_rejected()

    def test_transaction_rolls_back_cart_modification(self):

        state = self.create_state()

        with self.assertRaisesRegex(
            RuntimeError,
            "Forced rollback",
        ):

            with locked_cart_session(
                self.request
            ) as access:

                access.state.cart = {"42": 8}

                access.state.revision = 1

                access.state.save(
                    update_fields=[
                        "cart",
                        "revision",
                        "updated_at",
                    ]
                )

                raise RuntimeError("Forced rollback")

        state.refresh_from_db()

        self.assertEqual(
            state.cart,
            {"42": 2},
        )

        self.assertEqual(
            state.revision,
            0,
        )

    def test_database_contention_is_translated(self):

        with patch(
            "catalog.cart_state_services."
            "account_identity_transaction",
            side_effect=AccountIdentityBusyError(
                "Simulated database contention"
            ),
        ):

            with self.assertRaises(
                CartStateBusyError
            ):

                with locked_cart_session(
                    self.request
                ):

                    self.fail(
                        "Busy transaction granted access."
                    )

    def test_session_deletion_cascades_to_cart_state(self):

        self.create_state()

        self.assertTrue(
            CartState.objects.filter(
                session_id=self.session_key
            ).exists()
        )

        Session.objects.filter(
            session_key=self.session_key
        ).delete()

        self.assertFalse(
            CartState.objects.filter(
                session_id=self.session_key
            ).exists()
        )


    def test_initialization_imports_valid_legacy_cart(self):

        self.update_persisted_session(
            **{
                CART_SESSION_KEY: {
                    "42": 3,
                    "47": 1,
                    "invalid": 2,
                    "48": True,
                    "49": 11,
                    "50": 0,
                    "51": "2",
                },
                CHECKOUT_ATTEMPT_SESSION_KEY: {
                    "reference": "legacy-reference",
                    "user_id": str(self.customer.pk),
                },
            }
        )

        with initialized_cart_state(
            self.request
        ) as state:

            self.assertEqual(
                state.session_id,
                self.session_key,
            )

            self.assertEqual(
                state.user_id,
                self.customer.pk,
            )

            self.assertEqual(
                state.cart,
                {"42": 3, "47": 1},
            )

            self.assertEqual(
                state.checkout_attempt,
                {},
            )

            self.assertEqual(
                state.revision,
                0,
            )

        persisted = CartState.objects.get(
            session_id=self.session_key
        )

        self.assertEqual(
            persisted.cart,
            {"42": 3, "47": 1},
        )

        self.assertEqual(
            CartState.objects.count(),
            1,
        )

    def test_initialization_creates_empty_cart(self):

        with initialized_cart_state(
            self.request
        ) as state:

            self.assertEqual(state.cart, {})
            self.assertEqual(state.checkout_attempt, {})
            self.assertEqual(state.revision, 0)

        self.assertEqual(
            CartState.objects.count(),
            1,
        )

    def test_initialization_is_idempotent(self):

        self.update_persisted_session(
            **{
                CART_SESSION_KEY: {"42": 1},
            }
        )

        with initialized_cart_state(
            self.request
        ) as state:

            original_pk = state.pk

            original_updated_at = state.updated_at

        self.update_persisted_session(
            **{
                CART_SESSION_KEY: {"42": 8},
            }
        )

        with initialized_cart_state(
            self.request
        ) as state:

            self.assertEqual(
                state.pk,
                original_pk,
            )

            self.assertEqual(
                state.cart,
                {"42": 1},
            )

            self.assertEqual(
                state.updated_at,
                original_updated_at,
            )

        self.assertEqual(
            CartState.objects.count(),
            1,
        )

    def test_initialization_does_not_resurrect_consumed_cart(self):

        original = self.create_state(
            cart={},
            checkout_attempt={},
            revision=9,
        )

        self.update_persisted_session(
            **{
                CART_SESSION_KEY: {"42": 5},
                CHECKOUT_ATTEMPT_SESSION_KEY: {
                    "reference": "previous-reference",
                },
            }
        )

        with initialized_cart_state(
            self.request
        ) as state:

            self.assertEqual(state.pk, original.pk)
            self.assertEqual(state.cart, {})
            self.assertEqual(state.checkout_attempt, {})
            self.assertEqual(state.revision, 9)

        original.refresh_from_db()

        self.assertEqual(original.cart, {})
        self.assertEqual(original.revision, 9)

    def test_initialization_rolls_back_on_failure(self):

        self.update_persisted_session(
            **{
                CART_SESSION_KEY: {"42": 2},
            }
        )

        with self.assertRaisesRegex(
            RuntimeError,
            "Initialization rollback",
        ):

            with initialized_cart_state(
                self.request
            ) as state:

                self.assertEqual(
                    state.cart,
                    {"42": 2},
                )

                raise RuntimeError(
                    "Initialization rollback"
                )

        self.assertFalse(
            CartState.objects.exists()
        )

        persisted_session = SessionStore(
            session_key=self.session_key
        )

        self.assertEqual(
            persisted_session[CART_SESSION_KEY],
            {"42": 2},
        )

        # A subsequent valid request can initialize again.

        with initialized_cart_state(
            self.request
        ) as state:

            self.assertEqual(
                state.cart,
                {"42": 2},
            )

        self.assertEqual(
            CartState.objects.count(),
            1,
        )

    def test_initialization_rejects_revoked_session(self):

        profile = UserProfile.objects.get(
            user=self.customer
        )

        UserProfile.objects.filter(
            pk=profile.pk
        ).update(
            session_generation=(
                profile.session_generation + 1
            )
        )

        with self.assertRaises(CartStateAccessError):

            with initialized_cart_state(
                self.request
            ):

                self.fail(
                    "Revoked session initialized a cart."
                )

        self.assertFalse(
            CartState.objects.exists()
        )

    def test_initialization_isolates_separate_user_sessions(self):

        self.update_persisted_session(
            **{
                CART_SESSION_KEY: {"42": 2},
            }
        )

        second_client = Client()

        second_client.force_login(
            self.customer
        )

        second_session = second_client.session

        second_session[CART_SESSION_KEY] = {
            "47": 4,
        }

        second_session.save()

        second_request = SimpleNamespace(
            user=self.customer,
            session=second_session,
        )

        with initialized_cart_state(
            self.request
        ) as first:

            first_pk = first.pk

            self.assertEqual(
                first.cart,
                {"42": 2},
            )

        with initialized_cart_state(
            second_request
        ) as second:

            self.assertNotEqual(
                second.pk,
                first_pk,
            )

            self.assertEqual(
                second.user_id,
                self.customer.pk,
            )

            self.assertEqual(
                second.cart,
                {"47": 4},
            )

        self.assertEqual(
            CartState.objects.filter(
                user=self.customer
            ).count(),
            2,
        )

    def test_initialization_preserves_oversized_legacy_cart(self):

        from .cart import MAX_DISTINCT_CHECKOUT_ITEMS

        oversized_cart = {
            str(item_id): 1
            for item_id in range(
                1,
                MAX_DISTINCT_CHECKOUT_ITEMS + 2,
            )
        }

        self.update_persisted_session(
            **{
                CART_SESSION_KEY: oversized_cart,
            }
        )

        with initialized_cart_state(
            self.request
        ) as state:

            self.assertEqual(
                state.cart,
                oversized_cart,
            )

            self.assertEqual(
                len(state.cart),
                MAX_DISTINCT_CHECKOUT_ITEMS + 1,
            )

        # Oversized historical carts must remain available
        # for customer review and removal. Checkout limits
        # are enforced separately.


    def create_mutation_item(self):

        category = Category.objects.create(
            name="Mutation Test Category",
            slug="mutation-test-category",
            is_active=True,
        )

        return CatalogItem.objects.create(
            name="Mutation Test Service",
            slug="mutation-test-service",
            description="Transactional mutation fixture.",
            category=category,
            price="15.00",
            delivery_format="in_person",
            is_active=True,
            is_available=True,
        )

    def test_mutation_add_reads_latest_authoritative_cart(self):

        item = self.create_mutation_item()

        item_id = str(item.pk)

        state = self.create_state(
            cart={item_id: 1},
            checkout_attempt={"reference": "old-reference"},
            revision=4,
        )

        first_request = SimpleNamespace(
            user=self.customer,
            session=SessionStore(
                session_key=self.session_key
            ),
        )

        second_request = SimpleNamespace(
            user=self.customer,
            session=SessionStore(
                session_key=self.session_key
            ),
        )

        # Both requests cache their sessions before mutation.

        dict(first_request.session)
        dict(second_request.session)

        first = mutate_cart(
            first_request,
            action=CART_ADD,
            item_id=item_id,
        )

        second = mutate_cart(
            second_request,
            action=CART_ADD,
            item_id=item_id,
        )

        self.assertEqual(first.cart, {item_id: 2})
        self.assertEqual(first.revision, 5)
        self.assertTrue(first.changed)

        self.assertEqual(second.cart, {item_id: 3})
        self.assertEqual(second.revision, 6)
        self.assertTrue(second.changed)

        state.refresh_from_db()

        self.assertEqual(state.cart, {item_id: 3})
        self.assertEqual(state.revision, 6)
        self.assertEqual(state.checkout_attempt, {})

    def test_mutation_noop_preserves_checkout_attempt(self):

        item = self.create_mutation_item()

        item_id = str(item.pk)

        attempt = {"reference": "existing-attempt"}

        state = self.create_state(
            cart={item_id: 2},
            checkout_attempt=attempt,
            revision=5,
        )

        original_updated_at = state.updated_at

        result = mutate_cart(
            self.request,
            action=CART_UPDATE,
            item_id=item_id,
            quantity=2,
        )

        self.assertFalse(result.changed)
        self.assertEqual(result.revision, 5)

        state.refresh_from_db()

        self.assertEqual(state.checkout_attempt, attempt)
        self.assertEqual(state.updated_at, original_updated_at)

        result = mutate_cart(
            self.request,
            action=CART_UPDATE,
            item_id=item_id,
            quantity=3,
        )

        self.assertTrue(result.changed)

        state.refresh_from_db()

        self.assertEqual(state.cart, {item_id: 3})
        self.assertEqual(state.revision, 6)
        self.assertEqual(state.checkout_attempt, {})

    def test_mutation_enforces_quantity_limits(self):

        item = self.create_mutation_item()

        item_id = str(item.pk)

        original = {
            item_id: MAX_QUANTITY_PER_ITEM,
        }

        state = self.create_state(
            cart=original,
            revision=2,
        )

        with self.assertRaises(CartMutationError):

            mutate_cart(
                self.request,
                action=CART_ADD,
                item_id=item_id,
            )

        for value in (0, -1, 11, True, "2", 2.5, None):

            with self.subTest(quantity=value):

                with self.assertRaises(CartMutationError):

                    mutate_cart(
                        self.request,
                        action=CART_UPDATE,
                        item_id=item_id,
                        quantity=value,
                    )

        state.refresh_from_db()

        self.assertEqual(state.cart, original)
        self.assertEqual(state.revision, 2)

    def test_mutation_preserves_distinct_item_limit(self):

        item = self.create_mutation_item()

        original = {
            str(number): 1
            for number in range(
                1000000,
                1000000 + MAX_DISTINCT_CHECKOUT_ITEMS + 1,
            )
        }

        state = self.create_state(
            cart=original,
            revision=2,
        )

        with self.assertRaises(CartMutationError):

            mutate_cart(
                self.request,
                action=CART_ADD,
                item_id=str(item.pk),
            )

        state.refresh_from_db()

        self.assertEqual(state.cart, original)
        self.assertEqual(state.revision, 2)

        result = mutate_cart(
            self.request,
            action=CART_REMOVE_MISSING,
            item_id="1000000",
        )

        self.assertTrue(result.changed)

        self.assertEqual(
            len(result.cart),
            MAX_DISTINCT_CHECKOUT_ITEMS,
        )

        self.assertEqual(result.revision, 3)

    def test_mutation_rejects_hidden_or_unavailable_services(self):

        item = self.create_mutation_item()

        item_id = str(item.pk)

        state = self.create_state(
            cart={item_id: 1},
            revision=4,
        )

        cases = (
            {"is_active": False, "is_available": True},
            {"is_active": True, "is_available": False},
        )

        for values in cases:

            CatalogItem.objects.filter(
                pk=item.pk
            ).update(**values)

            for action, quantity in (
                (CART_ADD, None),
                (CART_UPDATE, 2),
            ):

                with self.subTest(
                    values=values,
                    action=action,
                ):

                    with self.assertRaises(CartMutationError):

                        mutate_cart(
                            self.request,
                            action=action,
                            item_id=item_id,
                            quantity=quantity,
                        )

        CatalogItem.objects.filter(
            pk=item.pk
        ).update(
            is_active=True,
            is_available=True,
        )

        Category.objects.filter(
            pk=item.category_id
        ).update(
            is_active=False
        )

        for action, quantity in (
            (CART_ADD, None),
            (CART_UPDATE, 2),
        ):

            with self.assertRaises(CartMutationError):

                mutate_cart(
                    self.request,
                    action=action,
                    item_id=item_id,
                    quantity=quantity,
                )

        state.refresh_from_db()

        self.assertEqual(state.cart, {item_id: 1})
        self.assertEqual(state.revision, 4)

    def test_mutation_can_remove_unavailable_service(self):

        item = self.create_mutation_item()

        item_id = str(item.pk)

        state = self.create_state(
            cart={item_id: 2},
            checkout_attempt={"reference": "old-attempt"},
            revision=3,
        )

        CatalogItem.objects.filter(
            pk=item.pk
        ).update(
            is_active=False,
            is_available=False,
        )

        result = mutate_cart(
            self.request,
            action=CART_REMOVE,
            item_id=item_id,
        )

        self.assertTrue(result.changed)

        state.refresh_from_db()

        self.assertEqual(state.cart, {})
        self.assertEqual(state.checkout_attempt, {})
        self.assertEqual(state.revision, 4)

    def test_mutation_missing_item_removal_is_restricted(self):

        item = self.create_mutation_item()

        item_id = str(item.pk)

        missing_id = "9223372036854775807"

        state = self.create_state(
            cart={
                item_id: 1,
                missing_id: 2,
            },
            revision=3,
        )

        with self.assertRaises(CartMutationError):

            mutate_cart(
                self.request,
                action=CART_REMOVE_MISSING,
                item_id=item_id,
            )

        with self.assertRaises(CartMutationError):

            mutate_cart(
                self.request,
                action=CART_REMOVE,
                item_id=missing_id,
            )

        result = mutate_cart(
            self.request,
            action=CART_REMOVE_MISSING,
            item_id=missing_id,
        )

        self.assertEqual(result.cart, {item_id: 1})
        self.assertTrue(result.changed)

        state.refresh_from_db()

        self.assertEqual(state.cart, {item_id: 1})
        self.assertEqual(state.revision, 4)

    def test_mutation_rejects_malformed_operations(self):

        item = self.create_mutation_item()

        item_id = str(item.pk)

        state = self.create_state(
            cart={item_id: 1},
            revision=3,
        )

        cases = (
            {"action": "replace", "item_id": item_id},
            {"action": [], "item_id": item_id},
            {"action": CART_ADD, "item_id": "01"},
            {"action": CART_ADD, "item_id": -1},
            {"action": CART_ADD, "item_id": "1" * 100},
            {
                "action": CART_ADD,
                "item_id": item_id,
                "quantity": 3,
            },
        )

        for values in cases:

            with self.subTest(values=values):

                with self.assertRaises(CartMutationError):

                    mutate_cart(
                        self.request,
                        **values,
                    )

        state.refresh_from_db()

        self.assertEqual(state.cart, {item_id: 1})
        self.assertEqual(state.revision, 3)

    def test_mutation_update_and_remove_require_cart_membership(self):

        item = self.create_mutation_item()

        item_id = str(item.pk)

        state = self.create_state(
            cart={},
            revision=3,
        )

        for action, quantity in (
            (CART_UPDATE, 2),
            (CART_REMOVE, None),
            (CART_REMOVE_MISSING, None),
        ):

            with self.subTest(action=action):

                with self.assertRaises(CartMutationError):

                    mutate_cart(
                        self.request,
                        action=action,
                        item_id=item_id,
                        quantity=quantity,
                    )

        state.refresh_from_db()

        self.assertEqual(state.cart, {})
        self.assertEqual(state.revision, 3)

    def test_mutation_rejects_revoked_session(self):

        item = self.create_mutation_item()

        item_id = str(item.pk)

        state = self.create_state(
            cart={item_id: 1},
            revision=3,
        )

        profile = UserProfile.objects.get(
            user=self.customer
        )

        UserProfile.objects.filter(
            pk=profile.pk
        ).update(
            session_generation=profile.session_generation + 1,
        )

        with self.assertRaises(CartStateAccessError):

            mutate_cart(
                self.request,
                action=CART_ADD,
                item_id=item_id,
            )

        state.refresh_from_db()

        self.assertEqual(state.cart, {item_id: 1})
        self.assertEqual(state.revision, 3)


    def test_snapshot_reads_latest_persisted_legacy_cart(self):

        self.update_persisted_session(
            **{
                CART_SESSION_KEY: {"42": 1},
            }
        )

        request = SimpleNamespace(
            user=self.customer,
            session=SessionStore(
                session_key=self.session_key
            ),
        )

        self.assertEqual(
            request.session.get(CART_SESSION_KEY),
            {"42": 1},
        )

        self.update_persisted_session(
            **{
                CART_SESSION_KEY: {
                    "42": 3,
                    "invalid": 2,
                    "47": True,
                },
            }
        )

        original_session = Session.objects.filter(
            session_key=self.session_key
        ).values().get()

        with patch(
            "catalog.cart_state_services."
            "account_identity_transaction",
            side_effect=AssertionError(
                "Read operation acquired the global write lock."
            ),
        ):

            snapshot = read_cart_snapshot(request)

        self.assertEqual(snapshot, {"42": 3})

        self.assertEqual(
            request.session.get(CART_SESSION_KEY),
            {"42": 1},
        )

        self.assertFalse(CartState.objects.exists())

        self.assertEqual(
            Session.objects.filter(
                session_key=self.session_key
            ).values().get(),
            original_session,
        )

    def test_snapshot_prioritizes_authoritative_cart(self):

        state = self.create_state(
            cart={},
            checkout_attempt={},
            revision=9,
        )

        self.update_persisted_session(
            **{
                CART_SESSION_KEY: {"42": 5},
            }
        )

        original = CartState.objects.filter(
            pk=state.pk
        ).values().get()

        snapshot = read_cart_snapshot(self.request)

        self.assertEqual(snapshot, {})

        # Modifying the returned dictionary must not
        # modify the authoritative database record.

        snapshot["42"] = 10

        self.assertEqual(
            read_cart_snapshot(self.request),
            {},
        )

        self.assertEqual(
            CartState.objects.filter(
                pk=state.pk
            ).values().get(),
            original,
        )

    def test_snapshot_rejects_mismatched_cart_owner(self):

        state = self.create_state(
            user=self.other_customer,
        )

        original = CartState.objects.filter(
            pk=state.pk
        ).values().get()

        with self.assertRaises(CartStateAccessError):

            read_cart_snapshot(self.request)

        self.assertEqual(
            CartState.objects.filter(
                pk=state.pk
            ).values().get(),
            original,
        )

    def test_snapshot_rejects_expired_session(self):

        self.create_state(
            cart={"42": 3},
        )

        Session.objects.filter(
            session_key=self.session_key
        ).update(
            expire_date=(
                timezone.now() - timedelta(seconds=1)
            )
        )

        with self.assertRaises(CartStateAccessError):

            read_cart_snapshot(self.request)

    def test_snapshot_rejects_revoked_session(self):

        state = self.create_state(
            cart={"42": 3},
            revision=4,
        )

        profile = UserProfile.objects.get(
            user=self.customer
        )

        UserProfile.objects.filter(
            pk=profile.pk
        ).update(
            session_generation=profile.session_generation + 1,
        )

        with self.assertRaises(CartStateAccessError):

            read_cart_snapshot(self.request)

        state.refresh_from_db()

        self.assertEqual(state.cart, {"42": 3})
        self.assertEqual(state.revision, 4)
