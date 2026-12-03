"""
Customer-facing checkout and order views for TaskFlow.

All payments are simulated.
"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import (
    sensitive_post_parameters,
    sensitive_variables,
)
from django.views.decorators.http import require_GET, require_POST

from .cart import (
    CART_SESSION_KEY,
    CHECKOUT_ATTEMPT_SESSION_KEY,
    load_cart,
)
from .checkout_attempt import (
    invalidate_checkout_attempt,
    issue_checkout_attempt,
    validate_attempt_quote,
    validate_checkout_attempt,
)
from .checkout_forms import CheckoutForm
from .checkout_service import (
    CheckoutError,
    get_checkout_quote,
)
from .checkout_transaction import complete_checkout
from .models import Order


def _render_checkout(request, quote, form, *, status=200):
    """
    Render the authoritative checkout summary and payment form.
    """

    return render(
        request,
        "catalog/checkout.html",
        {
            "page_title": "Checkout",
            "quote": quote,
            "form": form,
        },
        status=status,
    )


@never_cache
@login_required
@require_GET
def checkout(request):
    """
    Display checkout without creating any order.
    """

    try:

        quote = get_checkout_quote(
            load_cart(request)
        )

        attempt = issue_checkout_attempt(
            request,
            quote,
        )

    except CheckoutError as error:

        messages.error(request, str(error))

        return redirect("catalog:cart")

    form = CheckoutForm(
        quote=quote,
        checkout_reference=attempt.reference,
    )

    return _render_checkout(
        request,
        quote,
        form,
    )


@sensitive_post_parameters()
@never_cache
@login_required
@require_POST
@csrf_protect
@sensitive_variables()
def place_order(request):
    """
    Submit a reviewed checkout using the secure transaction service.
    """

    cart = load_cart(request)

    submitted_reference = request.POST.get(
        "checkout_reference"
    )

    try:

        attempt = validate_checkout_attempt(
            request,
            submitted_reference,
        )

        quote = get_checkout_quote(cart)

        validate_attempt_quote(
            attempt,
            quote,
        )

    except CheckoutError as error:

        messages.error(request, str(error))

        return redirect("catalog:cart")

    form = CheckoutForm(
        request.POST,
        request.FILES,
        quote=quote,
        checkout_reference=attempt.reference,
    )

    if not form.is_valid():

        return _render_checkout(
            request,
            quote,
            form,
            status=400,
        )

    try:

        order, created = complete_checkout(
            request,
            submitted_reference,
            payment_method=form.cleaned_data["payment_method"],
            delivery_methods=form.cleaned_data["delivery_methods"],
            card_scenario=form.cleaned_data["card_scenario"],
        )

    except CheckoutError as error:

        messages.error(request, str(error))

        return redirect("catalog:checkout")

    # Clear only the cart associated with the validated attempt.
    # Do not clear a different cart or a replacement reference
    # already present in this request's session state.
    stored_attempt = request.session.get(
        CHECKOUT_ATTEMPT_SESSION_KEY
    )

    if (
        isinstance(stored_attempt, dict)
        and stored_attempt.get("reference")
        == submitted_reference
        and load_cart(request) == cart
    ):
        request.session.pop(CART_SESSION_KEY, None)
        invalidate_checkout_attempt(request)

    if created:

        if (
            order.payment_method == Order.PaymentMethod.CARD
            and order.payment_status == Order.PaymentStatus.PAID
        ):

            messages.success(
                request,
                "Your payment has been accepted successfully "
                "(simulated). Your order has been placed. "
                "No real money has been charged.",
            )

        else:

            messages.success(
                request,
                "Your order has been placed successfully.",
            )

    else:

        messages.info(
            request,
            "This checkout has already been completed.",
        )

    return redirect(
        "catalog:order_confirmation",
        order_id=order.pk,
    )


@never_cache
@login_required
@require_GET
def order_confirmation(request, order_id):
    """
    Display confirmation details for a completed
    simulated checkout.

    Users may view only their own orders.
    """

    order = get_object_or_404(
        Order.objects.prefetch_related("items"),
        pk=order_id,
        user=request.user,
    )

    context = {
        "page_title": f"Order #{order.pk} Confirmation",
        "order": order,
        "order_items": order.items.all(),
    }

    return render(
        request,
        "catalog/order_confirmation.html",
        context
    )

@never_cache
@login_required
@require_GET
def order_history(request):
    """
    Display the authenticated user's simulated
    catalogue orders, newest first.

    Never expose orders belonging to other users.
    """

    # Enforce ownership at the database-query level.
    orders = (
        Order.objects
        .filter(user=request.user)
        .prefetch_related("items")
        .order_by("-created_at")
    )

    context = {
        "page_title": "My Orders",
        "orders": orders,
    }

    return render(
        request,
        "catalog/order_history.html",
        context
    )
