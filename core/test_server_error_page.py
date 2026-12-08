"""Exercise the production-mode 500 handler without exposing a live crash route."""

from django.contrib.auth.decorators import login_not_required
from django.test import Client, RequestFactory, TestCase, override_settings
from django.urls import get_resolver, path, reverse
from django.templatetags.static import static
from config import urls as application_urls
from core.error_views import server_error


# This URL configuration is selected only by the tests below.
@login_not_required
def _raise_test_exception(request):
    raise RuntimeError("confidential-server-error-test-marker")


handler404 = application_urls.handler404
handler500 = application_urls.handler500
urlpatterns = [
    path("__test_server_error__/", _raise_test_exception),
    *application_urls.urlpatterns,
]


@override_settings(DEBUG=False, ALLOWED_HOSTS=["testserver"], ROOT_URLCONF=__name__)
class CustomServerErrorPageTests(TestCase):
    def setUp(self):
        self.client = Client(raise_request_exception=False)
        self.url = "/__test_server_error__/"

    def test_application_root_resolves_custom_handler(self):
        self.assertIs(
            get_resolver("config.urls").resolve_error_handler(500),
            server_error,
        )

    def test_unhandled_exception_returns_branded_500(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 500)
        self.assertTemplateUsed(response, "500.html")
        self.assertContains(response, "Something went wrong", status_code=500)
        self.assertContains(response, "ERROR 500", status_code=500)
        self.assertContains(response, "TaskFlow", status_code=500)

    def test_error_does_not_disclose_request_or_exception_details(self):
        response = self.client.get(self.url, {"q": "private-query-marker-500"})
        for marker in (
            "confidential-server-error-test-marker", "private-query-marker-500",
            "__test_server_error__", "RuntimeError", "Traceback",
        ):
            with self.subTest(marker=marker):
                self.assertNotContains(response, marker, status_code=500)

    def test_error_is_not_cacheable(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 500)
        directives = {s.strip().lower() for s in response["Cache-Control"].split(",")}
        self.assertTrue({"no-cache", "no-store", "private", "max-age=0"} <= directives)
        self.assertIn("Expires", response.headers)

    def test_handler_needs_no_database_or_authenticated_context(self):
        request = RequestFactory().get(self.url)
        with self.assertNumQueries(0):
            response = server_error(request)
        for fragment in (
            f'href="{reverse("catalog:list")}"', f'href="{reverse("core:contact")}"',
            'href="#main-content"', 'id="main-content"', 'class="theme-toggle"',
            'name="robots" content="noindex"',
            f'href="{static("css/styles.css")}"',
            f'href="{static("css/error-pages.css")}"',
            f'src="{static("js/main.js")}"',
        ):
            with self.subTest(fragment=fragment):
                self.assertContains(response, fragment, status_code=500)

        self.assertEqual(self.client.get(reverse("core:contact")).status_code, 200)

    def test_head_request_preserves_status_without_body(self):
        response = self.client.head(self.url)
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.content, b"")
