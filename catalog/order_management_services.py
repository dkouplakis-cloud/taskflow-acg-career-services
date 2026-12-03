"""
Transactional administrator order management.

Revalidate current permissions, enforce lifecycle rules,
reject stale submissions and persist an audit entry
within the same database transaction.
"""

from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from core.account_identity import account_identity_transaction
from core.models import UserProfile

from .models import Order
from .order_lifecycle import (
    ACTION_LABELS,
    OrderLifecycleError,
    plan_order_transition,
)


class StaleOrderError(OrderLifecycleError):
    """The order changed after it was reviewed."""


def get_order_version(order):
    """
    Return the persisted update timestamp.

    This is an optimistic concurrency token,
    not an authentication or authorization token.
    """

    return order.updated_at.isoformat()


def _get_current_administrator(actor):
    """
    Revalidate application-level administrator privileges.

    Do not trust cached profiles, stale account objects,
    Django staff flags or superuser privileges alone.
    """

    if (
        not getattr(actor, "is_authenticated", False)
        or actor.pk is None
    ):
        raise PermissionDenied(
            "An active administrator account is required."
        )

    current_actor = (
        get_user_model()
        .objects
        .select_for_update()
        .filter(
            pk=actor.pk,
            is_active=True,
        )
        .first()
    )

    if current_actor is None:

        raise PermissionDenied(
            "An active administrator account is required."
        )

    authorized = UserProfile.objects.filter(
        user_id=current_actor.pk,
        role=UserProfile.Role.ADMIN,
    ).exists()

    if not authorized:

        raise PermissionDenied(
            "Administrator access is required."
        )

    return current_actor


def _record_order_change(actor, order, action, changes):
    """Persist a controlled, credential-free audit record."""

    details = "; ".join(
        f"{field}: {getattr(order, field)} -> {value}"
        for field, value in changes.items()
    )

    LogEntry.objects.create(
        user_id=actor.pk,
        content_type=ContentType.objects.get_for_model(
            Order
        ),
        object_id=str(order.pk),
        object_repr=f"Order #{order.pk}",
        action_flag=CHANGE,
        change_message=(
            f"{ACTION_LABELS[action]}. {details}"
        ),
    )


def apply_order_action(
    *,
    actor,
    order_id,
    action,
    expected_version,
):
    """
    Apply a single authorized lifecycle transition.

    The caller must supply the version displayed when
    the administrator originally reviewed the order.

    All persisted changes are derived from the validated
    lifecycle service, never arbitrary submitted fields.
    """

    # Cheap preliminary rejection. Authorization is
    # independently revalidated inside the transaction.
    if (
        not getattr(actor, "is_authenticated", False)
        or actor.pk is None
    ):
        raise PermissionDenied(
            "Administrator access is required."
        )

    if (
        type(order_id) is not int
        or not 1 <= order_id <= 9223372036854775807
    ):
        raise OrderLifecycleError(
            "Invalid order identifier."
        )

    if (
        not isinstance(action, str)
        or action not in ACTION_LABELS
    ):
        raise OrderLifecycleError(
            "Invalid order action."
        )

    if (
        not isinstance(expected_version, str)
        or not expected_version
        or len(expected_version) > 64
    ):
        raise StaleOrderError(
            "Refresh the order before continuing."
        )

    # Coordinate with existing account role and
    # activation management operations.
    with account_identity_transaction():

        with transaction.atomic():

            current_actor = (
                _get_current_administrator(actor)
            )

            order = (
                Order.objects
                .select_for_update()
                .get(pk=order_id)
            )

            if get_order_version(order) != expected_version:

                raise StaleOrderError(
                    "This order has changed. "
                    "Refresh the page and review its "
                    "current status."
                )

            changes = plan_order_transition(
                order,
                action,
            )

            # Conditional update provides an additional
            # optimistic concurrency check, including
            # on databases without row-level locking.
            updated_at = timezone.now()

            updated_count = Order.objects.filter(
                pk=order.pk,
                updated_at=order.updated_at,
                status=order.status,
                payment_status=order.payment_status,
                delivery_status=order.delivery_status,
            ).update(
                **changes,
                updated_at=updated_at,
            )

            if updated_count != 1:

                raise StaleOrderError(
                    "This order has changed. "
                    "Refresh the page and try again."
                )

            # Audit failure must roll back the update.
            _record_order_change(
                current_actor,
                order,
                action,
                changes,
            )

            order.refresh_from_db()

            return order
