"""
Minimal, secure error responses for TaskFlow.

Error templates deliberately avoid request-dependent
context processors and confidential application data.
"""

from django.http import HttpResponseNotFound
from django.template.loader import render_to_string
from django.views.decorators.cache import never_cache


@never_cache
def page_not_found(request, exception):
    """
    Return a branded HTTP 404 response.

    Do not disclose the requested path, exception details,
    account information or protected resource identifiers.
    """

    content = render_to_string("404.html")

    return HttpResponseNotFound(content)
