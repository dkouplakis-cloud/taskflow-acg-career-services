"""
Transactional access to authoritative shopping cart state.

Revalidate persisted authentication sessions before accessing
protected cart state. Do not rely on cached session payloads.

Payment credentials must never be persisted by this module.
"""

from contextlib import contextmanager
from dataclasses import dataclass

from django.conf import settings
from django.contrib.auth import (
    BACKEND_SESSION_KEY,
    HASH_SESSION_KEY,
    SESSION_KEY,
    get_user_model,
)
from django.contrib.sessions.models import Session
from django.db import OperationalError, transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare

from core.account_identity import (
    AccountIdentityBusyError,
    account_identity_transaction,
    is_account_database_contention,
)
from core.models import UserProfile
from core.session_security import SESSION_GENERATION_KEY

from .cart import (
    CART_SESSION_KEY,
    CHECKOUT_ATTEMPT_SESSION_KEY,
    MAX_DISTINCT_CHECKOUT_ITEMS,
    MAX_QUANTITY_PER_ITEM,
    is_valid_cart_item_id,
    sanitize_cart,
)
from .checkout_attempt import _parse_reference
from .checkout_service import CheckoutError
from .models import CartState, CatalogItem, Order
from .visibility import get_visible_category_ids


class CartStateAccessError(CheckoutError):
    """The authenticated cart session is no longer valid."""


class CartStateBusyError(CheckoutError):
    """Cart state is temporarily unavailable due to contention."""


@dataclass(frozen=True)
class LockedCartSession:
    """
    Cart information available inside a protected transaction.

    A missing state indicates that legacy cart initialization
    has not yet been performed.

    Legacy information is never authoritative after a state
    record exists.
    """

    session_key: str
    user_id: int
    state: CartState | None
    legacy_cart: dict
    legacy_attempt: dict


def _invalid_session():

    return CartStateAccessError(
        "Your shopping session is no longer valid. "
        "Please sign in again."
    )


def _get_authenticated_identity(request):

    user = request.user

    if (
        not user.is_authenticated
        or not user.is_active
        or user.pk is None
    ):

        raise _invalid_session()

    session_key = request.session.session_key

    if (
        not isinstance(session_key, str)
        or not 1 <= len(session_key) <= 40
    ):

        raise _invalid_session()

    return user.pk, session_key


def _get_persisted_session_data(user_id, session_key, *, lock_session=True):
    """
    Validate authentication against current database records.

    Write operations require the shared synchronization lock.
    Read-only operations may disable session row locking.
    """

    current_user = (
        get_user_model()
        .objects.filter(
            pk=user_id,
            is_active=True,
        )
        .first()
    )

    if current_user is None:

        raise _invalid_session()

    sessions = Session.objects.all()

    if lock_session:
        sessions = sessions.select_for_update()

    session_record = (
        sessions.filter(
            session_key=session_key,
            expire_date__gt=timezone.now(),
        )
        .first()
    )

    if session_record is None:

        raise _invalid_session()

    data = session_record.get_decoded()

    if not isinstance(data, dict):

        raise _invalid_session()

    if data.get(SESSION_KEY) != str(user_id):

        raise _invalid_session()

    backend = data.get(BACKEND_SESSION_KEY)

    if backend not in settings.AUTHENTICATION_BACKENDS:

        raise _invalid_session()

    stored_hash = data.get(HASH_SESSION_KEY)

    if (
        not isinstance(stored_hash, str)
        or not constant_time_compare(
            stored_hash,
            current_user.get_session_auth_hash(),
        )
    ):

        raise _invalid_session()

    generation = data.get(SESSION_GENERATION_KEY)

    if type(generation) is not int or generation < 1:

        raise _invalid_session()

    current_generation = (
        UserProfile.objects.filter(
            user_id=user_id,
            session_generation=generation,
        )
        .exists()
    )

    if not current_generation:

        raise _invalid_session()

    return data


def _extract_legacy_attempt(data):
    """
    Expose only recognized legacy checkout metadata.

    Initialization must independently validate this metadata
    before deciding whether it can be used or discarded.
    """

    stored = data.get(CHECKOUT_ATTEMPT_SESSION_KEY)

    if not isinstance(stored, dict):

        return {}

    recognized = (
        "reference",
        "user_id",
        "quote_fingerprint",
        "issued_at",
    )

    return {
        name: stored[name]
        for name in recognized
        if name in stored
    }


@contextmanager
def locked_cart_session(request):
    """
    Acquire protected access to a customer's cart state.

    Reuse the application's existing database synchronization
    mechanism, including controlled SQLite contention handling.

    Consumers must complete protected reads and writes before
    leaving this context.

    This service does not yet initialize or consume carts.
    """

    user_id, session_key = _get_authenticated_identity(
        request
    )

    try:

        with account_identity_transaction():

            persisted = _get_persisted_session_data(
                user_id,
                session_key,
            )

            state = (
                CartState.objects
                .select_for_update()
                .filter(session_id=session_key)
                .first()
            )

            if state is not None:

                if state.user_id != user_id:

                    raise _invalid_session()

                # Never re-import stale legacy session data
                # after authoritative state has been created.

                legacy_cart = {}
                legacy_attempt = {}

            else:

                legacy_cart = sanitize_cart(
                    persisted.get(CART_SESSION_KEY, {})
                )

                legacy_attempt = _extract_legacy_attempt(
                    persisted
                )

            yield LockedCartSession(
                session_key=session_key,
                user_id=user_id,
                state=state,
                legacy_cart=legacy_cart,
                legacy_attempt=legacy_attempt,
            )

    except AccountIdentityBusyError as error:

        raise CartStateBusyError(
            "Your cart is temporarily busy. "
            "Please try again."
        ) from error


def _reconcile_legacy_cart(access):
    """
    Recover legacy carts without resurrecting an order
    that was committed before session cleanup completed.

    Only discard cart contents when an owned, committed
    checkout reference and exact historical item quantities
    establish that the cart has already been purchased.
    """

    cart = sanitize_cart(access.legacy_cart)

    if not cart:

        return cart

    metadata = access.legacy_attempt

    if metadata.get("user_id") != str(access.user_id):

        return cart

    reference = _parse_reference(
        metadata.get("reference")
    )

    if reference is None:

        return cart

    existing_order = Order.objects.filter(
        user_id=access.user_id,
        checkout_reference=reference,
    ).first()

    if existing_order is None:

        return cart

    historical_cart = {}

    for item_id, quantity in (
        existing_order.items.values_list(
            "catalog_item_id",
            "quantity",
        )
    ):

        key = str(item_id)

        historical_cart[key] = (
            historical_cart.get(key, 0) + quantity
        )

    if historical_cart and historical_cart == cart:

        return {}

    # Ambiguous or changed carts must not be silently deleted.
    # Preserve the selections but discard the legacy attempt.

    return cart


@contextmanager
def initialized_cart_state(request):
    """
    Retrieve or initialize authoritative cart state.

    Import legacy cart contents only when no authoritative
    state exists for the authenticated session.

    Legacy checkout attempts are deliberately discarded.
    Customers must review a fresh authoritative quote
    before completing a new checkout.

    All initialization and subsequent protected operations
    execute within the same database transaction.
    """

    with locked_cart_session(request) as access:

        state = access.state

        if state is None:

            state = CartState.objects.create(
                session_id=access.session_key,
                user_id=access.user_id,
                cart=_reconcile_legacy_cart(access),
                checkout_attempt={},
                revision=0,
            )

        yield state

CART_ADD = "add"
CART_UPDATE = "update"
CART_REMOVE = "remove"
CART_REMOVE_MISSING = "remove_missing"


class CartMutationError(CheckoutError):
    """A requested cart modification is invalid."""


@dataclass(frozen=True)
class CartMutationResult:
    """Snapshot of the result of a protected cart operation."""

    cart: dict
    revision: int
    changed: bool


def mutate_cart(request, *, action, item_id, quantity=None):
    """
    Modify the latest authoritative cart under a database lock.

    Never accept a complete replacement cart from the client.

    Successful changes increment the cart revision and invalidate
    the existing checkout attempt in the same transaction.
    """

    if (
        not isinstance(action, str)
        or action not in (
            CART_ADD,
            CART_UPDATE,
            CART_REMOVE,
            CART_REMOVE_MISSING,
        )
    ):

        raise CartMutationError(
            "Invalid cart operation."
        )

    if not is_valid_cart_item_id(item_id):

        raise CartMutationError(
            "Invalid catalogue item."
        )

    if action == CART_UPDATE:

        if (
            type(quantity) is not int
            or not 1 <= quantity <= MAX_QUANTITY_PER_ITEM
        ):

            raise CartMutationError(
                "Please choose a valid quantity."
            )

    elif quantity is not None:

        raise CartMutationError(
            "Unexpected quantity information."
        )

    with initialized_cart_state(request) as state:

        original = sanitize_cart(state.cart)

        if (
            not isinstance(state.cart, dict)
            or original != state.cart
        ):

            raise CartMutationError(
                "Your cart contains invalid stored information."
            )

        cart = original.copy()

        if action in (CART_ADD, CART_UPDATE):

            available = CatalogItem.objects.filter(
                pk=int(item_id),
                is_active=True,
                is_available=True,
                category_id__in=get_visible_category_ids(),
            ).exists()

            if not available:

                raise CartMutationError(
                    "This service is not currently available."
                )

        if action == CART_ADD:

            if (
                item_id not in cart
                and len(cart) >= MAX_DISTINCT_CHECKOUT_ITEMS
            ):

                raise CartMutationError(
                    "Your cart has reached the maximum number "
                    "of different services."
                )

            current_quantity = cart.get(item_id, 0)

            if current_quantity >= MAX_QUANTITY_PER_ITEM:

                raise CartMutationError(
                    "You have reached the maximum quantity "
                    "allowed for this service."
                )

            cart[item_id] = current_quantity + 1

        else:

            if item_id not in cart:

                raise CartMutationError(
                    "This service is not in your cart."
                )

            if action == CART_UPDATE:

                cart[item_id] = quantity

            else:

                item_exists = CatalogItem.objects.filter(
                    pk=int(item_id)
                ).exists()

                if action == CART_REMOVE and not item_exists:

                    raise CartMutationError(
                        "Use the deleted service removal option."
                    )

                if action == CART_REMOVE_MISSING and item_exists:

                    raise CartMutationError(
                        "This service still exists. "
                        "Use its regular removal option."
                    )

                del cart[item_id]

        # A no-op must not invalidate an unchanged checkout.

        if cart == original:

            return CartMutationResult(
                cart=cart.copy(),
                revision=state.revision,
                changed=False,
            )

        next_revision = state.revision + 1

        # The database lock serializes participating operations.
        # The revision check adds defensive conflict detection.

        updated_rows = CartState.objects.filter(
            pk=state.pk,
            user_id=state.user_id,
            revision=state.revision,
        ).update(
            cart=cart,
            checkout_attempt={},
            revision=next_revision,
            updated_at=timezone.now(),
        )

        if updated_rows != 1:

            raise CartStateBusyError(
                "Your cart has changed. Please try again."
            )

        return CartMutationResult(
            cart=cart.copy(),
            revision=next_revision,
            changed=True,
        )


def read_cart_snapshot(request):
    """
    Return a validated, independent cart snapshot.

    Read-only consumers must not initialize CartState,
    modify checkout attempts or acquire the global
    account synchronization write lock.

    This snapshot is for presentation only. Cart mutations
    and checkout must re-read state inside their protected
    write transactions.
    """

    user_id, session_key = _get_authenticated_identity(
        request
    )

    try:

        with transaction.atomic():

            persisted = _get_persisted_session_data(
                user_id,
                session_key,
                lock_session=False,
            )

            state = CartState.objects.filter(
                session_id=session_key,
            ).first()

            if state is not None:

                if state.user_id != user_id:

                    raise _invalid_session()

                return sanitize_cart(state.cart)

            legacy = LockedCartSession(
                session_key=session_key,
                user_id=user_id,
                state=None,
                legacy_cart=sanitize_cart(
                    persisted.get(CART_SESSION_KEY, {})
                ),
                legacy_attempt=_extract_legacy_attempt(
                    persisted
                ),
            )

            return _reconcile_legacy_cart(legacy)

    except OperationalError as error:

        if not is_account_database_contention(error):

            raise

        raise CartStateBusyError(
            "Your cart is temporarily busy. "
            "Please try again."
        ) from error
