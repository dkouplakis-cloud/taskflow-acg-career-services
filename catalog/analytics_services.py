
"""
Database-driven business analytics for TaskFlow.

Calculate aggregate catalogue, order, engagement and
rating statistics without exposing personal account data.

The calling view must enforce administrator authorization
and validate reporting filters before invoking this service.
"""

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import (
    Avg,
    Count,
    DecimalField,
    ExpressionWrapper,
    F,
    Q,
    Sum,
)
from django.db.models.functions import TruncDate
from django.utils import timezone

from .activity import SEARCH_CATEGORY_PREFIX
from .analytics_forms import MAX_REPORTING_DAYS
from .models import (
    CatalogActivity,
    CatalogItem,
    CatalogRating,
    Category,
    Order,
    OrderItem,
)
from .visibility import get_visible_category_ids


POPULAR_SERVICE_LIMIT = 10

POSITIVE_RATING_THRESHOLD = 4

ACTIVE_ORDER_STATUSES = (
    Order.OrderStatus.PLACED,
    Order.OrderStatus.CONFIRMED,
)


def _get_category_scope(categories, selected_slug):
    """
    Return the selected category and all its descendants.

    Include inactive categories for administrative reporting.
    Track visited IDs to prevent circular traversal.
    """

    if not selected_slug:
        return set(categories)

    selected = next(
        (
            category
            for category in categories.values()
            if category.slug == selected_slug
        ),
        None,
    )

    if selected is None:
        raise ValidationError(
            "The selected category no longer exists."
        )

    children = defaultdict(list)

    for category in categories.values():
        children[category.parent_id].append(
            category.pk
        )

    scoped_ids = set()
    remaining = [selected.pk]

    while remaining:

        category_id = remaining.pop()

        if category_id in scoped_ids:
            continue

        scoped_ids.add(category_id)

        remaining.extend(
            children.get(category_id, ())
        )

    return scoped_ids


def _get_distribution_group(
    category_id,
    categories,
    scoped_ids,
):
    """
    Identify the highest category within the selected scope.

    Each catalogue item contributes to exactly one group.
    """

    current_id = category_id
    visited = set()

    while current_id in categories:

        if current_id in visited:
            return category_id

        visited.add(current_id)

        parent_id = categories[
            current_id
        ].parent_id

        if (
            parent_id is None
            or parent_id not in scoped_ids
            or parent_id not in categories
        ):
            return current_id

        current_id = parent_id

    return category_id


def _money_string(value):
    """
    Return simulated monetary values with two decimal places.

    Keep monetary values as strings in the JSON response.
    """

    amount = value if value is not None else Decimal("0.00")

    return format(
        amount.quantize(Decimal("0.01")),
        "f",
    )


def _date_series(start_date, end_date, daily_counts):
    """
    Produce a continuous daily series, including zero days.
    """

    number_of_days = (
        end_date - start_date
    ).days + 1

    return [
        {
            "date": day.isoformat(),
            "count": daily_counts.get(day, 0),
        }
        for day in (
            start_date + timedelta(days=offset)
            for offset in range(number_of_days)
        )
    ]


def _get_catalogue_statistics(
    items,
    categories,
    scoped_ids,
    start_date,
    end_date,
):
    """
    Calculate current inventory and period-specific additions.
    """

    visible_category_ids = get_visible_category_ids()

    statistics = items.aggregate(
        total_items=Count("pk"),

        available_items=Count(
            "pk",
            filter=Q(
                is_active=True,
                is_available=True,
                category_id__in=visible_category_ids,
            ),
        ),

        free_items=Count(
            "pk",
            filter=Q(price=Decimal("0.00")),
        ),

        paid_items=Count(
            "pk",
            filter=Q(price__gt=Decimal("0.00")),
        ),

        new_items=Count(
            "pk",
            filter=Q(
                created_at__date__range=(
                    start_date,
                    end_date,
                )
            ),
        ),
    )

    # Aggregate direct category counts in the database
    # before rolling them up into reporting groups.
    category_counts = (
        items.order_by()
        .values("category_id")
        .annotate(count=Count("pk"))
    )

    grouped_counts = defaultdict(int)

    for row in category_counts:

        group_id = _get_distribution_group(
            row["category_id"],
            categories,
            scoped_ids,
        )

        grouped_counts[group_id] += row["count"]

    distribution = [
        {
            "category_id": category_id,
            "label": categories[category_id].name,
            "count": count,
        }
        for category_id, count in grouped_counts.items()
    ]

    distribution.sort(
        key=lambda row: (
            -row["count"],
            row["label"].casefold(),
            row["category_id"],
        )
    )

    return {
        **statistics,
        "category_distribution": distribution,
    }


def _get_order_statistics(
    items,
    start_date,
    end_date,
):
    """
    Calculate order statistics from scoped historical lines.

    Cancelled orders are reported separately and excluded
    from ordered quantities and simulated monetary values.
    """

    lines = OrderItem.objects.filter(
        catalog_item_id__in=items.values("pk"),
        order__created_at__date__range=(
            start_date,
            end_date,
        ),
    )

    order_statistics = lines.aggregate(
        total_orders=Count(
            "order_id",
            distinct=True,
        ),

        placed_orders=Count(
            "order_id",
            distinct=True,
            filter=Q(
                order__status=Order.OrderStatus.PLACED
            ),
        ),

        confirmed_orders=Count(
            "order_id",
            distinct=True,
            filter=Q(
                order__status=Order.OrderStatus.CONFIRMED
            ),
        ),

        cancelled_orders=Count(
            "order_id",
            distinct=True,
            filter=Q(
                order__status=Order.OrderStatus.CANCELLED
            ),
        ),
    )

    active_lines = lines.filter(
        order__status__in=ACTIVE_ORDER_STATUSES
    )

    # OrderItem.subtotal is a Python property.
    # Calculate the line value using an ORM expression.
    line_value = ExpressionWrapper(
        F("quantity") * F("unit_price"),
        output_field=DecimalField(
            max_digits=24,
            decimal_places=2,
        ),
    )

    active_statistics = active_lines.aggregate(
        active_orders=Count(
            "order_id",
            distinct=True,
        ),

        ordered_units=Sum(
            "quantity",
            default=0,
        ),

        simulated_order_value=Sum(
            line_value,
            default=Decimal("0.00"),
        ),
    )

    daily_rows = (
        active_lines.order_by()
        .annotate(
            day=TruncDate(
                "order__created_at",
                tzinfo=timezone.get_current_timezone(),
            )
        )
        .values("day")
        .annotate(
            count=Count(
                "order_id",
                distinct=True,
            )
        )
        .order_by("day")
    )

    daily_counts = {
        row["day"]: row["count"]
        for row in daily_rows
    }

    return {
        **order_statistics,

        "active_orders": (
            active_statistics["active_orders"]
        ),

        "ordered_units": (
            active_statistics["ordered_units"]
        ),

        "simulated_order_value": _money_string(
            active_statistics["simulated_order_value"]
        ),

        "daily_orders": _date_series(
            start_date,
            end_date,
            daily_counts,
        ),
    }


def _get_engagement_statistics(
    items,
    scoped_ids,
    start_date,
    end_date,
):
    """
    Calculate recorded catalogue engagement.

    Search signals use controlled category identifiers.
    Never return raw search queries or account identifiers.
    """

    search_tokens = [
        f"{SEARCH_CATEGORY_PREFIX}{category_id}"
        for category_id in sorted(scoped_ids)
    ]

    view_filter = Q(
        activity_type=CatalogActivity.ActivityType.VIEW,
        item_id__in=items.values("pk"),
    )

    search_filter = Q(
        activity_type=CatalogActivity.ActivityType.SEARCH,
        item__isnull=True,
        search_query__in=search_tokens,
    )

    activities = CatalogActivity.objects.filter(
        view_filter | search_filter,
        created_at__date__range=(
            start_date,
            end_date,
        ),
    )

    statistics = activities.aggregate(
        total_interactions=Count("pk"),

        item_views=Count(
            "pk",
            filter=Q(
                activity_type=CatalogActivity.ActivityType.VIEW
            ),
        ),

        search_signals=Count(
            "pk",
            filter=Q(
                activity_type=CatalogActivity.ActivityType.SEARCH
            ),
        ),

        engaged_accounts=Count(
            "user_id",
            distinct=True,
        ),
    )

    daily_rows = (
        activities.order_by()
        .annotate(
            day=TruncDate(
                "created_at",
                tzinfo=timezone.get_current_timezone(),
            )
        )
        .values("day")
        .annotate(count=Count("pk"))
        .order_by("day")
    )

    daily_counts = {
        row["day"]: row["count"]
        for row in daily_rows
    }

    popular_rows = (
        activities.filter(
            activity_type=CatalogActivity.ActivityType.VIEW
        )
        .order_by()
        .values(
            "item_id",
            "item__name",
        )
        .annotate(count=Count("pk"))
        .order_by(
            "-count",
            "item__name",
            "item_id",
        )[:POPULAR_SERVICE_LIMIT]
    )

    popular_services = [
        {
            "item_id": row["item_id"],
            "label": row["item__name"],
            "count": row["count"],
        }
        for row in popular_rows
    ]

    return {
        **statistics,

        "daily_engagement": _date_series(
            start_date,
            end_date,
            daily_counts,
        ),

        "popular_services": popular_services,
    }


def _get_rating_statistics(
    items,
    start_date,
    end_date,
):
    """
    Calculate current ratings last updated within the period.

    Ratings are mutable records, not historical rating events.
    """

    ratings = CatalogRating.objects.filter(
        item_id__in=items.values("pk"),
        updated_at__date__range=(
            start_date,
            end_date,
        ),
    )

    statistics = ratings.aggregate(
        total_ratings=Count("pk"),

        average_rating=Avg("score"),

        positive_ratings=Count(
            "pk",
            filter=Q(
                score__gte=POSITIVE_RATING_THRESHOLD
            ),
        ),
    )

    total_ratings = statistics["total_ratings"]
    average_rating = statistics["average_rating"]

    positive_percentage = (
        round(
            statistics["positive_ratings"]
            / total_ratings * 100,
            1,
        )
        if total_ratings
        else None
    )

    score_counts = dict(
        ratings.order_by()
        .values("score")
        .annotate(count=Count("pk"))
        .values_list("score", "count")
    )

    return {
        "total_ratings": total_ratings,

        "average_rating": (
            round(average_rating, 2)
            if average_rating is not None
            else None
        ),

        "positive_ratings": (
            statistics["positive_ratings"]
        ),

        "positive_percentage": positive_percentage,

        "rating_distribution": [
            {
                "score": score,
                "count": score_counts.get(score, 0),
            }
            for score in range(1, 6)
        ],
    }


@transaction.atomic
def get_analytics_data(
    *,
    start_date,
    end_date,
    category="",
):
    """
    Return JSON-compatible aggregate analytics data.

    The caller must enforce administrator authorization.
    Date boundaries are inclusive in the application timezone.
    """

    # Enforce bounded date ranges at the service boundary
    # as well as in the HTTP filter form.
    if (
        type(start_date) is not date
        or type(end_date) is not date
    ):
        raise ValidationError(
            "Reporting dates must be valid dates."
        )

    reporting_days = (
        end_date - start_date
    ).days + 1

    if (
        reporting_days < 1
        or reporting_days > MAX_REPORTING_DAYS
        or end_date > timezone.localdate()
    ):
        raise ValidationError(
            "Invalid reporting period."
        )

    categories = {
        category_object.pk: category_object
        for category_object in Category.objects.all()
    }

    scoped_ids = _get_category_scope(
        categories,
        category,
    )

    items = CatalogItem.objects.filter(
        category_id__in=scoped_ids
    ).order_by()

    return {
        "filters": {
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "category": category,
            "reporting_days": reporting_days,
        },

        "catalogue": _get_catalogue_statistics(
            items,
            categories,
            scoped_ids,
            start_date,
            end_date,
        ),

        "orders": _get_order_statistics(
            items,
            start_date,
            end_date,
        ),

        "engagement": _get_engagement_statistics(
            items,
            scoped_ids,
            start_date,
            end_date,
        ),

        "ratings": _get_rating_statistics(
            items,
            start_date,
            end_date,
        ),
    }