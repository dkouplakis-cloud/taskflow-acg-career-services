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

from .cart_http import cart_state_http_errors
from .cart_state_services import (
    CartStateAccessError,
    CartStateBusyError,
    locked_cart_session,
)
from .checkout_attempt import _parse_reference
from .checkout_forms import CARD_FIELD_NAMES, CheckoutForm
from .checkout_service import CheckoutError
from .checkout_state import (
    complete_state_checkout,
    prepare_checkout,
    validate_state_checkout,
)
from .checkout_transaction import _get_existing_order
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
@cart_state_http_errors
def checkout(request):
    """Review the authoritative cart and its checkout reference."""

    try:
        quote, attempt = prepare_checkout(request)

    except (CartStateAccessError, CartStateBusyError):
        raise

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
@cart_state_http_errors
def place_order(request):
    """Complete an authoritative checkout or recover its order."""

    if (
        request.GET
        or len(request.POST.getlist("checkout_reference")) != 1
    ):
        messages.error(
            request,
            "Your checkout submission is invalid.",
        )
        return redirect("catalog:cart")

    submitted_reference = request.POST.get(
        "checkout_reference"
    )

    reference = _parse_reference(submitted_reference)

    if reference is None:
        messages.error(
            request,
            "Your checkout reference is invalid.",
        )
        return redirect("catalog:cart")

    try:
        with locked_cart_session(request) as access:

            existing = _get_existing_order(
                request.user,
                reference,
            )

            if existing is not None:

                # Validate the replay payload structure using
                # historical order items, not the current cart.

                allowed_fields = {
                    "checkout_reference",
                    "csrfmiddlewaretoken",
                    "payment_method",
                    *CARD_FIELD_NAMES,
                }

                allowed_fields.update(
                    f"delivery_{item_id}"
                    for item_id in existing.items.values_list(
                        "catalog_item_id",
                        flat=True,
                    )
                )

                if (
                    request.FILES
                    or set(request.POST) - allowed_fields
                    or any(
                        len(request.POST.getlist(name)) != 1
                        for name in request.POST
                    )
                ):
                    messages.error(
                        request,
                        "Your checkout submission is invalid.",
                    )
                    return redirect("catalog:cart")

                return redirect(
                    "catalog:order_confirmation",
                    order_id=existing.pk,
                )

            if access.state is None:
                raise CheckoutError(
                    "Please review your cart before checkout."
                )

            quote, attempt = validate_state_checkout(
                access.state,
                submitted_reference,
            )

    except (CartStateAccessError, CartStateBusyError):
        raise

    except CheckoutError as error:
        messages.error(request, str(error))
        return redirect("catalog:cart")

    # Form validation occurs without holding the write lock.
    # Final checkout independently revalidates the latest
    # cart, reference, quote and authenticated session.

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
        order, created = complete_state_checkout(
            request,
            submitted_reference,
            payment_method=form.cleaned_data["payment_method"],
            delivery_methods=form.cleaned_data["delivery_methods"],
            card_scenario=form.cleaned_data["card_scenario"],
        )

    except (CartStateAccessError, CartStateBusyError):
        raise

    except CheckoutError as error:
        messages.error(request, str(error))
        return redirect("catalog:checkout")

    # No session-based cart cleanup is performed here.
    # Order creation and cart consumption are atomic.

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
