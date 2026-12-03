
"""
Checkout business logic for TaskFlow.

Creates simulated orders from validated session
cart data. No real payments are processed.
"""

from decimal import Decimal
from django.db import transaction
from .cart import (
    MAX_DISTINCT_CHECKOUT_ITEMS,
    MAX_QUANTITY_PER_ITEM,
    is_valid_cart_item_id,
)
from .models import CatalogItem, Order, OrderItem
from .visibility import get_visible_category_ids

class CheckoutError(Exception):
    """
    Raised when a shopping cart cannot be checked out.
    """
    pass



MAX_ORDER_TOTAL = Decimal("99999999.99")


def get_checkout_quote(cart, *, lock_items=False):
    """
    Validate a cart and calculate an authoritative checkout quote.

    Never trust client-supplied prices or delivery formats.

    When lock_items is True, the caller must already be
    inside an atomic database transaction.
    """

    if not isinstance(cart, dict):
        raise CheckoutError("Invalid shopping cart.")

    if not cart:
        raise CheckoutError("Your cart is empty.")

    if len(cart) > MAX_DISTINCT_CHECKOUT_ITEMS:
        raise CheckoutError(
            "Your cart contains too many different services."
        )

    item_ids = []

    for item_id, quantity in cart.items():

        # Bound identifiers before integer conversion.
        # Accept canonical positive ASCII integer identifiers only.
        if not is_valid_cart_item_id(item_id):
            raise CheckoutError(
                "Your cart contains an invalid service identifier."
            )

        numeric_id = int(item_id)

        # Reject booleans, strings, fractions and excessive quantities.
        if (
            type(quantity) is not int
            or not 1 <= quantity <= MAX_QUANTITY_PER_ITEM
        ):
            raise CheckoutError(
                "Your cart contains an invalid service quantity."
            )

        item_ids.append(numeric_id)

    visible_category_ids = get_visible_category_ids()

    queryset = CatalogItem.objects.filter(
        pk__in=item_ids,
        is_active=True,
        is_available=True,
        category_id__in=visible_category_ids,
    ).order_by("pk")

    if lock_items:
        queryset = queryset.select_for_update()

    items = list(queryset)

    # Never silently omit unavailable or missing services.
    if len(items) != len(cart):
        raise CheckoutError(
            "One or more selected services are no "
            "longer available. Please review your cart."
        )

    lines = []
    total_amount = Decimal("0.00")
    total_quantity = 0
    delivery_methods = set()

    valid_delivery_methods = set(
        CatalogItem.DeliveryFormat.values
    )

    for item in items:

        quantity = cart[str(item.pk)]
        price = item.price

        if (
            not isinstance(price, Decimal)
            or not price.is_finite()
            or price < Decimal("0.00")
        ):
            raise CheckoutError(
                "A selected service has invalid pricing."
            )

        if item.delivery_format not in valid_delivery_methods:
            raise CheckoutError(
                "A selected service has an invalid delivery format."
            )

        subtotal = price * quantity
        total_amount += subtotal

        if total_amount > MAX_ORDER_TOTAL:
            raise CheckoutError(
                "Your order exceeds the maximum permitted total."
            )

        total_quantity += quantity
        delivery_methods.add(item.delivery_format)

        lines.append({
            "item": item,
            "quantity": quantity,
            "subtotal": subtotal,
            "delivery_method": item.delivery_format,
        })

    if len(delivery_methods) == 1:
        delivery_method = next(iter(delivery_methods))
    else:
        delivery_method = Order.DeliveryMethod.MIXED

    return {
        "lines": lines,
        "total_amount": total_amount,
        "total_quantity": total_quantity,
        "delivery_method": delivery_method,
    }


def _persist_order(
    user,
    quote,
    *,
    delivery_methods=None,
    **order_fields,
):
    """
    Persist an order and its historical line snapshots.

    The caller must execute this function inside an atomic
    database transaction after validating the checkout.
    """

    order = Order.objects.create(
        user=user,
        total_amount=quote["total_amount"],
        status=Order.OrderStatus.PLACED,
        **order_fields,
    )

    order_items = []

    for line in quote["lines"]:

        item = line["item"]

        delivery_method = (
            delivery_methods[str(item.pk)]
            if delivery_methods is not None
            else Order.DeliveryMethod.NOT_RECORDED
        )

        order_items.append(
            OrderItem(
                order=order,
                catalog_item=item,
                item_name=item.name,
                quantity=line["quantity"],
                unit_price=item.price,
                delivery_method=delivery_method,
            )
        )

    OrderItem.objects.bulk_create(order_items)

    return order


def create_order_from_cart(user, cart):
    """
    Legacy simulated checkout entry point.

    Retained temporarily during migration to the dedicated
    checkout transaction workflow.
    """

    if not user.is_authenticated or not user.is_active:
        raise CheckoutError(
            "You must be signed in to place an order."
        )

    if not cart:
        raise CheckoutError(
            "Your cart is empty."
        )

    with transaction.atomic():

        quote = get_checkout_quote(
            cart,
            lock_items=True,
        )

        return _persist_order(user, quote)
