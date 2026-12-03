"""
Protected administrator order management views.

Provide server-rendered order management, validated
search filters and controlled lifecycle actions.
"""

import re

from decimal import Decimal
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.admin.models import LogEntry
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied
from django.core.paginator import EmptyPage, Paginator
from django.db.models import Count, Q, Sum, Value
from django.db.models.functions import Concat
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST, require_safe

from core.account_identity import AccountIdentityBusyError
from core.models import UserProfile
from core.permissions import role_required

from .models import Order
from .order_lifecycle import (
    ACTION_LABELS,
    OrderLifecycleError,
    get_available_order_actions,
)
from .order_management_forms import (
    OrderManagementActionForm,
    OrderManagementFilterForm,
)
from .order_management_services import (
    StaleOrderError,
    apply_order_action,
    get_order_version,
)


MAX_ORDER_ID = 9223372036854775807
ORDERS_PER_PAGE = 20


def _require_active_administrator(request):

    if not request.user.is_active:

        raise PermissionDenied(
            "An active administrator account is required."
        )


def _validate_order_id(pk):

    if (
        type(pk) is not int
        or not 1 <= pk <= MAX_ORDER_ID
    ):
        raise Http404("Order not found.")


def _get_order_statistics():
    """Calculate genuine organization-wide statistics."""

    active_statuses = (
        Order.OrderStatus.PLACED,
        Order.OrderStatus.CONFIRMED,
    )

    return Order.objects.aggregate(

        total_orders=Count("pk"),

        paid_revenue=Sum(
            "total_amount",
            filter=Q(
                status__in=active_statuses,
                payment_status=Order.PaymentStatus.PAID,
            ),
            default=Decimal("0.00"),
        ),

        pending_deliveries=Count(
            "pk",
            filter=Q(
                status__in=active_statuses,
                delivery_status=Order.DeliveryStatus.PENDING,
            ),
        ),

        completed_deliveries=Count(
            "pk",
            filter=Q(
                status=Order.OrderStatus.CONFIRMED,
                delivery_status=Order.DeliveryStatus.COMPLETED,
            ),
        ),
    )


def _get_filtered_orders(filters):
    """Apply validated parameters using the Django ORM."""

    queryset = (
        Order.objects
        .select_related("user")
        .order_by("-created_at", "-pk")
    )

    query = filters.get("q", "")

    if query:

        queryset = queryset.annotate(
            customer_full_name=Concat(
                "user__first_name",
                Value(" "),
                "user__last_name",
            )
        )

        search = (
            Q(user__username__icontains=query)
            | Q(user__first_name__icontains=query)
            | Q(user__last_name__icontains=query)
            | Q(user__email__icontains=query)
            | Q(customer_full_name__icontains=query)
        )

        reference = (
            query[1:]
            if query.startswith("#")
            else query
        )

        if re.fullmatch(r"[0-9]{1,19}", reference):

            order_id = int(reference)

            if 1 <= order_id <= MAX_ORDER_ID:

                search |= Q(pk=order_id)

        queryset = queryset.filter(search)

    for field in (
        "status",
        "payment_status",
        "delivery_status",
    ):

        value = filters.get(field)

        if value:

            queryset = queryset.filter(
                **{field: value}
            )

    return queryset


def _pagination_url(filters, page_number):

    parameters = {
        key: value
        for key, value in filters.items()
        if key != "page" and value
    }

    parameters["page"] = page_number

    return "?" + urlencode(parameters)


@never_cache
@role_required(UserProfile.Role.ADMIN)
@require_safe
def order_list(request):
    """Display administrator order search and management."""

    _require_active_administrator(request)

    form = OrderManagementFilterForm(request.GET)

    context = {
        "page_title": "Order Management",
        "statistics": _get_order_statistics(),
        "filter_form": form,
        "page_obj": None,
        "previous_url": None,
        "next_url": None,
        "filter_error": "",
    }

    if not form.is_valid():

        # Do not redisplay oversized or unexpected input.
        context["filter_form"] = (
            OrderManagementFilterForm()
        )

        context["filter_error"] = (
            "The order filters are invalid. "
            "Review your search and try again."
        )

        return render(
            request,
            "catalog/management/order_list.html",
            context,
            status=400,
        )

    filters = form.cleaned_data

    queryset = _get_filtered_orders(filters)

    paginator = Paginator(
        queryset,
        ORDERS_PER_PAGE,
    )

    try:

        page_obj = paginator.page(
            filters.get("page") or 1
        )

    except EmptyPage:

        context["filter_error"] = (
            "The requested results page is unavailable."
        )

        return render(
            request,
            "catalog/management/order_list.html",
            context,
            status=400,
        )

    context["page_obj"] = page_obj

    if page_obj.has_previous():

        context["previous_url"] = _pagination_url(
            filters,
            page_obj.previous_page_number(),
        )

    if page_obj.has_next():

        context["next_url"] = _pagination_url(
            filters,
            page_obj.next_page_number(),
        )

    return render(
        request,
        "catalog/management/order_list.html",
        context,
    )


def _render_order_detail(
    request,
    pk,
    *,
    error_message="",
    status=200,
):
    """Render a fresh order state and available actions."""

    _validate_order_id(pk)

    order = get_object_or_404(
        Order.objects
        .select_related("user")
        .prefetch_related("items"),
        pk=pk,
    )

    available_actions = [
        {
            "value": action,
            "label": ACTION_LABELS[action],
        }
        for action in get_available_order_actions(order)
    ]

    audit_entries = (
        LogEntry.objects
        .filter(
            content_type=(
                ContentType.objects.get_for_model(Order)
            ),
            object_id=str(order.pk),
        )
        .select_related("user")
        .order_by("-action_time", "-pk")[:50]
    )

    return render(
        request,
        "catalog/management/order_detail.html",
        {
            "page_title": f"Manage Order #{order.pk}",
            "order": order,
            "order_items": order.items.all(),
            "available_actions": available_actions,
            "expected_version": get_order_version(order),
            "audit_entries": audit_entries,
            "error_message": error_message,
        },
        status=status,
    )


@never_cache
@role_required(UserProfile.Role.ADMIN)
@require_safe
def order_detail(request, pk):
    """Inspect an individual customer order."""

    _require_active_administrator(request)

    return _render_order_detail(request, pk)


@never_cache
@role_required(UserProfile.Role.ADMIN)
@require_POST
@csrf_protect
def order_action(request, pk):
    """Apply one validated administrator lifecycle action."""

    _require_active_administrator(request)

    _validate_order_id(pk)

    form = OrderManagementActionForm(
        data=request.POST,
        files=request.FILES,
    )

    if request.GET or not form.is_valid():

        return _render_order_detail(
            request,
            pk,
            error_message=(
                "The submitted order action is invalid. "
                "Review the current order and try again."
            ),
            status=400,
        )

    try:

        apply_order_action(
            actor=request.user,
            order_id=pk,
            action=form.cleaned_data["action"],
            expected_version=(
                form.cleaned_data["expected_version"]
            ),
        )

    except Order.DoesNotExist:

        raise Http404("Order not found.") from None

    except StaleOrderError as error:

        return _render_order_detail(
            request,
            pk,
            error_message=str(error),
            status=409,
        )

    except OrderLifecycleError as error:

        return _render_order_detail(
            request,
            pk,
            error_message=str(error),
            status=400,
        )

    except AccountIdentityBusyError:

        # Avoid additional database queries while
        # temporary contention may still be present.
        response = HttpResponse(
            "Order management is temporarily busy. "
            "Please return to the order details page "
            "and review its current status before retrying.",
            status=503,
            content_type="text/plain; charset=utf-8",
        )

        response["Retry-After"] = "2"

        return response

    messages.success(
        request,
        "The order has been updated successfully.",
    )

    return redirect(
        "catalog_management:order_detail",
        pk=pk,
    )
