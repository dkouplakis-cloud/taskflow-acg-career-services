
"""
Shopping cart views for TaskFlow.

Cart modifications require an authenticated user
and an HTTP POST request.
"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST

from decimal import Decimal
from django.shortcuts import render
from django.views.decorators.http import require_safe


from .cart import (
    MAX_DISTINCT_CHECKOUT_ITEMS,
    MAX_QUANTITY_PER_ITEM,
)
from .cart_http import cart_state_http_errors
from .cart_state_services import (
    CART_ADD,
    CART_UPDATE,
    CART_REMOVE,
    CART_REMOVE_MISSING,
    CartMutationError,
    mutate_cart,
    read_cart_snapshot,
)
from django.views.decorators.cache import never_cache
from .models import CatalogItem
from .visibility import get_visible_category_ids


@login_required
@require_POST
@cart_state_http_errors
def add_to_cart(request, slug):
    """Add an available service to the authoritative cart."""

    item = get_object_or_404(
        CatalogItem,
        slug=slug,
        is_active=True,
        is_available=True,
        category_id__in=get_visible_category_ids(),
    )

    try:
        mutate_cart(
            request,
            action=CART_ADD,
            item_id=str(item.pk),
        )

    except CartMutationError as error:
        messages.warning(request, str(error))

    else:
        messages.success(
            request,
            f"{item.name} was added to your cart.",
        )

    return redirect(
        "catalog:detail",
        slug=item.slug,
    )

@never_cache
@login_required
@require_safe
@cart_state_http_errors
def cart_detail(request):
    """
    Display the authenticated user's shopping cart.

    Include unavailable services so users can
    identify and remove them.

    Prices are retrieved from the database.
    """

    cart = read_cart_snapshot(request)

    # Retrieve categories belonging to active hierarchies.
    visible_category_ids = get_visible_category_ids()

    # Retrieve all existing cart items, including
    # services that have become unavailable.
    items = (
        CatalogItem.objects
        .filter(pk__in=cart.keys())
        .select_related("category")
        .order_by("name", "pk")
    )

    cart_lines = []
    total_amount = Decimal("0.00")
    total_quantity = 0
    has_unavailable_items = False

    # Track which cart items still exist in the database.
    existing_item_ids = set()

    for item in items:
        existing_item_ids.add(str(item.pk))
        quantity = cart[str(item.pk)]
        subtotal = item.price * quantity

        # Check service availability and its complete
        # category hierarchy before allowing checkout.
        can_checkout = (
            item.is_active
            and item.is_available
            and item.category_id in visible_category_ids
        )

        if not can_checkout:
            has_unavailable_items = True

        cart_lines.append({
            "item": item,
            "quantity": quantity,
            "subtotal": subtotal,
            "can_checkout": can_checkout,
        })

        total_amount += subtotal
        total_quantity += quantity

    # Identify session entries whose catalogue records
    # have been deleted from the database.
    missing_item_ids = [
        item_id
        for item_id in cart
        if item_id not in existing_item_ids
    ]

    if missing_item_ids:
        has_unavailable_items = True

    cart_limit_exceeded = (
        len(cart) > MAX_DISTINCT_CHECKOUT_ITEMS
    )

    checkout_blocked = (
        has_unavailable_items or cart_limit_exceeded
    )

    context = {
        "page_title": "My Cart",
        "cart_lines": cart_lines,
        "total_amount": total_amount,
        "total_quantity": total_quantity,
        "has_unavailable_items": has_unavailable_items,
        "cart_limit_exceeded": cart_limit_exceeded,
        "checkout_blocked": checkout_blocked,
        "max_distinct_items": MAX_DISTINCT_CHECKOUT_ITEMS,
        "missing_item_ids": missing_item_ids,
    }

    return render(
        request,
        "catalog/cart_detail.html",
        context
    )

@login_required
@require_POST
@cart_state_http_errors
def update_cart_quantity(request, slug):
    """Update an available service in the authoritative cart."""

    item = get_object_or_404(
        CatalogItem,
        slug=slug,
        is_active=True,
        is_available=True,
        category_id__in=get_visible_category_ids(),
    )

    quantity_text = request.POST.get("quantity", "")

    valid_quantities = {
        str(number)
        for number in range(1, MAX_QUANTITY_PER_ITEM + 1)
    }

    if (
        len(request.POST.getlist("quantity")) != 1
        or quantity_text not in valid_quantities
    ):
        messages.error(
            request,
            "Please choose a quantity between "
            f"1 and {MAX_QUANTITY_PER_ITEM}.",
        )
        return redirect("catalog:cart")

    try:
        mutate_cart(
            request,
            action=CART_UPDATE,
            item_id=str(item.pk),
            quantity=int(quantity_text),
        )

    except CartMutationError as error:
        messages.warning(request, str(error))

    else:
        messages.success(
            request,
            f"Quantity updated for {item.name}.",
        )

    return redirect("catalog:cart")

@login_required
@require_POST
@cart_state_http_errors
def remove_from_cart(request, slug):
    """Remove a service, including unavailable services."""

    item = get_object_or_404(
        CatalogItem,
        slug=slug,
    )

    try:
        mutate_cart(
            request,
            action=CART_REMOVE,
            item_id=str(item.pk),
        )

    except CartMutationError as error:
        messages.warning(request, str(error))

    else:
        messages.success(
            request,
            f"{item.name} was removed from your cart.",
        )

    return redirect("catalog:cart")

@login_required
@require_POST
@cart_state_http_errors
def remove_missing_cart_item(request, item_id):
    """Remove an authoritative cart entry for a deleted service."""

    try:
        mutate_cart(
            request,
            action=CART_REMOVE_MISSING,
            item_id=str(item_id),
        )

    except CartMutationError as error:
        messages.warning(request, str(error))

    else:
        messages.success(
            request,
            "The deleted service was removed from your cart.",
        )

    return redirect("catalog:cart")
