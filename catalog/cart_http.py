"""
Controlled HTTP responses for authoritative cart access failures.
"""

from functools import wraps

from django.http import HttpResponse, HttpResponseForbidden
from django.views.decorators.cache import never_cache

from .cart_state_services import (
    CartStateAccessError,
    CartStateBusyError,
)


def cart_state_http_errors(view):
    """Translate recognized cart access failures safely."""

    @never_cache
    @wraps(view)
    def wrapped(request, *args, **kwargs):

        try:
            return view(request, *args, **kwargs)

        except CartStateAccessError:
            return HttpResponseForbidden(
                "Your shopping session is no longer valid. "
                "Please sign in again."
            )

        except CartStateBusyError:
            return HttpResponse(
                "Your cart is temporarily busy. "
                "Please try again.",
                status=503,
                headers={"Retry-After": "2"},
            )

    return wrapped
