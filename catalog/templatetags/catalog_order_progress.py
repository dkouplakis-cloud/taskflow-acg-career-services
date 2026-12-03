"""
Template access to verified order progress information.
"""

from django import template

from catalog.order_lifecycle import get_order_progress


register = template.Library()


@register.filter
def order_progress(order):
    """Expose read-only order progress presentation data."""

    return get_order_progress(order)
