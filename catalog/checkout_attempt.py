"""
Server-issued checkout attempts and authoritative quote fingerprints.

Checkout attempts are bound to an authenticated user's session.
No payment credentials are collected or stored.
"""

import hashlib
import json
import re

from dataclasses import dataclass
from time import time
from uuid import UUID, uuid4

from .cart import CHECKOUT_ATTEMPT_SESSION_KEY
from .checkout_service import CheckoutError


CHECKOUT_ATTEMPT_TTL_SECONDS = 30 * 60


@dataclass(frozen=True)
class CheckoutAttempt:
    reference: UUID
    user_id: str
    quote_fingerprint: str
    issued_at: int


def get_quote_fingerprint(quote):
    """
    Produce a deterministic fingerprint of an authoritative quote.

    Include individual prices and quantities, rather than relying
    exclusively on the order total.
    """

    lines = [
        {
            "item_id": str(line["item"].pk),
            "item_name": line["item"].name,
            "unit_price": format(line["item"].price, ".2f"),
            "quantity": line["quantity"],
            "delivery_method": str(line["delivery_method"]),
        }
        for line in quote["lines"]
    ]

    lines.sort(key=lambda line: int(line["item_id"]))

    payload = {
        "version": 1,
        "lines": lines,
        "total_amount": format(
            quote["total_amount"],
            ".2f",
        ),
        "total_quantity": quote["total_quantity"],
        "delivery_method": str(quote["delivery_method"]),
    }

    serialized = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )

    return hashlib.sha256(
        serialized.encode("utf-8")
    ).hexdigest()


def _get_authenticated_user_id(request):
    user = request.user

    if (
        not user.is_authenticated
        or not user.is_active
        or user.pk is None
    ):
        raise CheckoutError(
            "You must be signed in to complete checkout."
        )

    return str(user.pk)


def _parse_reference(value):
    """
    Accept canonical UUID v4 strings only.
    """

    if not isinstance(value, str) or len(value) != 36:
        return None

    try:
        reference = UUID(value)
    except (ValueError, AttributeError):
        return None

    if reference.version != 4 or str(reference) != value:
        return None

    return reference


def read_attempt_data(stored, user_id, now):
    """
    Validate server-maintained checkout attempt metadata.

    Shared by legacy sessions and authoritative cart state.
    """

    if not isinstance(stored, dict):
        return None

    reference = _parse_reference(
        stored.get("reference")
    )

    owner = stored.get("user_id")
    fingerprint = stored.get("quote_fingerprint")
    issued_at = stored.get("issued_at")

    if reference is None or owner != user_id:
        return None

    if (
        not isinstance(fingerprint, str)
        or re.fullmatch(
            r"[0-9a-f]{64}",
            fingerprint,
        ) is None
    ):
        return None

    if type(issued_at) is not int:
        return None

    age = now - issued_at

    if not 0 <= age < CHECKOUT_ATTEMPT_TTL_SECONDS:
        return None

    return CheckoutAttempt(
        reference=reference,
        user_id=user_id,
        quote_fingerprint=fingerprint,
        issued_at=issued_at,
    )


def _read_attempt(request, user_id, now):
    """Read and validate a legacy session checkout attempt."""

    return read_attempt_data(
        request.session.get(CHECKOUT_ATTEMPT_SESSION_KEY),
        user_id,
        now,
    )


def issue_checkout_attempt(request, quote):
    """
    Issue a new attempt or reuse an unchanged valid attempt.

    Refreshing an unchanged checkout page must not unnecessarily
    generate additional checkout references.
    """

    user_id = _get_authenticated_user_id(request)
    fingerprint = get_quote_fingerprint(quote)
    now = int(time())

    existing = _read_attempt(
        request,
        user_id,
        now,
    )

    if (
        existing is not None
        and existing.quote_fingerprint == fingerprint
    ):
        return existing

    attempt = CheckoutAttempt(
        reference=uuid4(),
        user_id=user_id,
        quote_fingerprint=fingerprint,
        issued_at=now,
    )

    request.session[CHECKOUT_ATTEMPT_SESSION_KEY] = {
        "reference": str(attempt.reference),
        "user_id": attempt.user_id,
        "quote_fingerprint": attempt.quote_fingerprint,
        "issued_at": attempt.issued_at,
    }

    return attempt


def validate_checkout_attempt(request, submitted_reference):
    """
    Validate a customer-submitted checkout reference.

    Never accept a client-supplied quote fingerprint.
    """

    user_id = _get_authenticated_user_id(request)

    reference = _parse_reference(
        submitted_reference
    )

    attempt = _read_attempt(
        request,
        user_id,
        int(time()),
    )

    if (
        reference is None
        or attempt is None
        or reference != attempt.reference
    ):
        raise CheckoutError(
            "Your checkout session is invalid or has expired. "
            "Please review your cart and try again."
        )

    return attempt


def validate_attempt_quote(attempt, quote):
    """
    Reject changed checkout information before order creation.

    The final transaction must call this function using a newly
    calculated authoritative quote.
    """

    if attempt.quote_fingerprint != get_quote_fingerprint(quote):
        raise CheckoutError(
            "Your checkout information has changed. "
            "Please review the updated details before continuing."
        )


def invalidate_checkout_attempt(request):
    """
    Remove the current attempt following a cart modification.
    """

    request.session.pop(
        CHECKOUT_ATTEMPT_SESSION_KEY,
        None,
    )
