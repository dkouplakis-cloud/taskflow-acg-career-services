"""
HTTP security and integration regression tests for
TaskFlow administrator order management.
"""

import re

from decimal import Decimal
from urllib.parse import parse_qs, urlencode, urlsplit
from unittest.mock import patch
from uuid import uuid4

from django.contrib.admin.models import LogEntry
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse

from core.account_identity import AccountIdentityBusyError
from core.models import UserProfile

from .models import Order
from .order_lifecycle import (
    CANCEL_ORDER,
    COMPLETE_DELIVERY,
    CONFIRM_ORDER,
    RECORD_CASH_PAYMENT,
    SCHEDULE_DELIVERY,
    START_DELIVERY,
)
from .order_management_services import get_order_version


class OrderManagementHTTPTests(TestCase):

    @classmethod
    def setUpTestData(cls):

        User = get_user_model()

        cls.administrator = User.objects.create_user(
            username="http_order_admin",
        )

        cls.administrator.profile.role = (
            UserProfile.Role.ADMIN
        )
        cls.administrator.profile.save(
            update_fields=["role"],
        )

        cls.customer = User.objects.create_user(
            username="http_order_customer",
            first_name="Example",
            last_name="Customer",
            email="customer@example.com",
        )

        cls.other_customer = User.objects.create_user(
            username="http_other_customer",
        )

        cls.order = Order.objects.create(
            user=cls.customer,
            status=Order.OrderStatus.PLACED,
            payment_method=Order.PaymentMethod.CARD,
            payment_status=Order.PaymentStatus.PAID,
            delivery_method=Order.DeliveryMethod.IN_PERSON,
            delivery_status=Order.DeliveryStatus.PENDING,
            total_amount=Decimal("45.00"),
            checkout_reference=uuid4(),
        )

        cls.legacy_order = Order.objects.create(
            user=cls.other_customer,
            total_amount=Decimal("0.00"),
        )

    def setUp(self):

        self.client.force_login(self.administrator)

        self.list_url = reverse(
            "catalog_management:order_list"
        )

        self.detail_url = reverse(
            "catalog_management:order_detail",
            kwargs={"pk": self.order.pk},
        )

        self.action_url = reverse(
            "catalog_management:order_action",
            kwargs={"pk": self.order.pk},
        )

        self.original_version = get_order_version(
            self.order
        )

    def action_data(self, **overrides):

        data = {
            "action": CONFIRM_ORDER,
            "expected_version": self.original_version,
        }

        data.update(overrides)

        return data

    def audit_entries(self):

        return LogEntry.objects.filter(
            content_type=(
                ContentType.objects.get_for_model(Order)
            ),
            object_id=str(self.order.pk),
        )

    def assert_order_unchanged(self):

        self.order.refresh_from_db()

        self.assertEqual(
            self.order.status,
            Order.OrderStatus.PLACED,
        )

        self.assertEqual(
            self.order.delivery_status,
            Order.DeliveryStatus.PENDING,
        )

        self.assertEqual(
            self.order.payment_status,
            Order.PaymentStatus.PAID,
        )

        self.assertEqual(
            self.order.total_amount,
            Decimal("45.00"),
        )

        self.assertEqual(
            self.order.user_id,
            self.customer.pk,
        )

        self.assertEqual(
            get_order_version(self.order),
            self.original_version,
        )

        self.assertFalse(
            self.audit_entries().exists()
        )

    def csrf_client(self):
        """Create a client with real CSRF checks enabled."""

        client = Client(enforce_csrf_checks=True)

        client.force_login(self.administrator)

        response = client.get(self.detail_url)

        self.assertEqual(response.status_code, 200)

        match = re.search(
            r'name="csrfmiddlewaretoken"\s+value="([^"]+)"',
            response.content.decode(),
        )

        self.assertIsNotNone(match)

        return client, match.group(1)

    def test_administrator_list_and_statistics(self):

        response = self.client.get(self.list_url)

        self.assertEqual(response.status_code, 200)

        self.assertTemplateUsed(
            response,
            "catalog/management/order_list.html",
        )

        statistics = response.context["statistics"]

        self.assertEqual(statistics["total_orders"], 2)

        self.assertEqual(
            statistics["paid_revenue"],
            Decimal("45.00"),
        )

        self.assertEqual(
            statistics["pending_deliveries"],
            1,
        )

        self.assertEqual(
            statistics["completed_deliveries"],
            0,
        )

        self.assertContains(
            response,
            self.customer.username,
        )

    def test_detail_displays_only_available_actions(self):

        response = self.client.get(self.detail_url)

        self.assertEqual(response.status_code, 200)

        self.assertTemplateUsed(
            response,
            "catalog/management/order_detail.html",
        )

        actions = {
            item["value"]
            for item in response.context["available_actions"]
        }

        self.assertEqual(
            actions,
            {CONFIRM_ORDER, CANCEL_ORDER},
        )

        self.assertContains(response, "Paid (Simulated)")

        self.assertContains(
            response,
            self.customer.email,
        )

    def test_legacy_order_remains_read_only(self):

        detail_url = reverse(
            "catalog_management:order_detail",
            kwargs={"pk": self.legacy_order.pk},
        )

        action_url = reverse(
            "catalog_management:order_action",
            kwargs={"pk": self.legacy_order.pk},
        )

        response = self.client.get(detail_url)

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            response.context["available_actions"],
            [],
        )

        response = self.client.post(
            action_url,
            {
                "action": CANCEL_ORDER,
                "expected_version": get_order_version(
                    self.legacy_order
                ),
            },
        )

        self.assertEqual(response.status_code, 400)

        self.legacy_order.refresh_from_db()

        self.assertEqual(
            self.legacy_order.status,
            Order.OrderStatus.PLACED,
        )

    def test_anonymous_access_is_rejected(self):

        self.client.logout()

        for url in (self.list_url, self.detail_url):

            with self.subTest(url=url):

                response = self.client.get(url)

                self.assertEqual(
                    response.status_code,
                    302,
                )

        response = self.client.post(
            self.action_url,
            self.action_data(),
        )

        self.assertEqual(response.status_code, 302)

        self.assert_order_unchanged()

    def test_all_nonadministrator_roles_are_rejected(self):

        for role in UserProfile.Role.values:

            if role == UserProfile.Role.ADMIN:
                continue

            with self.subTest(role=role):

                UserProfile.objects.filter(
                    user_id=self.customer.pk
                ).update(role=role)

                self.client.force_login(self.customer)

                for url in (
                    self.list_url,
                    self.detail_url,
                ):

                    response = self.client.get(url)

                    self.assertEqual(
                        response.status_code,
                        403,
                    )

                response = self.client.post(
                    self.action_url,
                    self.action_data(),
                )

                self.assertEqual(
                    response.status_code,
                    403,
                )

        self.assert_order_unchanged()

    def test_superuser_flags_cannot_bypass_role(self):

        get_user_model().objects.filter(
            pk=self.customer.pk
        ).update(
            is_staff=True,
            is_superuser=True,
        )

        self.customer.refresh_from_db()

        self.client.force_login(self.customer)

        self.assertEqual(
            self.client.get(self.list_url).status_code,
            403,
        )

        self.assertEqual(
            self.client.post(
                self.action_url,
                self.action_data(),
            ).status_code,
            403,
        )

        self.assert_order_unchanged()

    def test_revoked_administrator_session_is_rejected(self):

        self.assertEqual(
            self.client.get(self.detail_url).status_code,
            200,
        )

        UserProfile.objects.filter(
            user_id=self.administrator.pk
        ).update(role=UserProfile.Role.REGULAR)

        self.assertEqual(
            self.client.get(self.detail_url).status_code,
            403,
        )

        response = self.client.post(
            self.action_url,
            self.action_data(),
        )

        self.assertEqual(response.status_code, 403)

        self.assert_order_unchanged()

    def test_inactive_administrator_is_rejected(self):

        get_user_model().objects.filter(
            pk=self.administrator.pk
        ).update(is_active=False)

        response = self.client.get(self.detail_url)

        self.assertIn(response.status_code, (302, 403))

        response = self.client.post(
            self.action_url,
            self.action_data(),
        )

        self.assertIn(response.status_code, (302, 403))

        self.assert_order_unchanged()

    def test_http_method_restrictions(self):

        for url in (self.list_url, self.detail_url):

            for method in (
                "post", "put", "patch", "delete", "options"
            ):

                with self.subTest(url=url, method=method):

                    response = getattr(
                        self.client,
                        method,
                    )(url)

                    self.assertEqual(
                        response.status_code,
                        405,
                    )

        for method in (
            "get", "head", "put", "patch",
            "delete", "options"
        ):

            with self.subTest(method=method):

                response = getattr(
                    self.client,
                    method,
                )(self.action_url)

                self.assertEqual(
                    response.status_code,
                    405,
                )

        self.assert_order_unchanged()

    def test_missing_and_invalid_csrf_tokens(self):

        client, token = self.csrf_client()

        for data in (
            self.action_data(),
            self.action_data(
                csrfmiddlewaretoken="invalid-token",
            ),
        ):

            response = client.post(
                self.action_url,
                data,
            )

            self.assertEqual(response.status_code, 403)

        self.assert_order_unchanged()

    def test_cross_origin_submission_rejected(self):

        client, token = self.csrf_client()

        response = client.post(
            self.action_url,
            self.action_data(
                csrfmiddlewaretoken=token,
            ),
            HTTP_ORIGIN="https://untrusted.example",
        )

        self.assertEqual(response.status_code, 403)

        self.assert_order_unchanged()

    def test_valid_csrf_action_updates_order_and_audit(self):

        client, token = self.csrf_client()

        response = client.post(
            self.action_url,
            self.action_data(
                csrfmiddlewaretoken=token,
            ),
        )

        self.assertRedirects(
            response,
            self.detail_url,
            fetch_redirect_response=False,
        )

        self.order.refresh_from_db()

        self.assertEqual(
            self.order.status,
            Order.OrderStatus.CONFIRMED,
        )

        entry = self.audit_entries().get()

        self.assertEqual(
            entry.user_id,
            self.administrator.pk,
        )

        self.assertIn(
            "status: placed -> confirmed",
            entry.change_message,
        )

        response = client.get(self.detail_url)

        self.assertContains(
            response,
            "status: placed -&gt; confirmed",
        )

    def test_stale_action_returns_conflict(self):

        response = self.client.post(
            self.action_url,
            self.action_data(),
        )

        self.assertEqual(response.status_code, 302)

        response = self.client.post(
            self.action_url,
            self.action_data(action=SCHEDULE_DELIVERY),
        )

        self.assertEqual(response.status_code, 409)

        self.order.refresh_from_db()

        self.assertEqual(
            self.order.status,
            Order.OrderStatus.CONFIRMED,
        )

        self.assertEqual(
            self.order.delivery_status,
            Order.DeliveryStatus.PENDING,
        )

        self.assertEqual(
            self.audit_entries().count(),
            1,
        )

    def test_invalid_lifecycle_actions_rejected(self):

        for action in (
            COMPLETE_DELIVERY,
            START_DELIVERY,
            SCHEDULE_DELIVERY,
            RECORD_CASH_PAYMENT,
            "force_paid",
        ):

            with self.subTest(action=action):

                response = self.client.post(
                    self.action_url,
                    self.action_data(action=action),
                )

                self.assertEqual(
                    response.status_code,
                    400,
                )

        self.assert_order_unchanged()

    def test_mass_assignment_attempts_rejected(self):

        for field in (
            "user_id",
            "total_amount",
            "payment_method",
            "payment_status",
            "delivery_status",
            "checkout_reference",
            "is_superuser",
        ):

            with self.subTest(field=field):

                response = self.client.post(
                    self.action_url,
                    self.action_data(
                        **{field: "tampered"}
                    ),
                )

                self.assertEqual(
                    response.status_code,
                    400,
                )

        self.assert_order_unchanged()

    def test_duplicate_action_parameters_rejected(self):

        body = urlencode([
            ("action", CONFIRM_ORDER),
            ("action", CANCEL_ORDER),
            ("expected_version", self.original_version),
        ])

        response = self.client.post(
            self.action_url,
            data=body,
            content_type=(
                "application/x-www-form-urlencoded"
            ),
        )

        self.assertEqual(response.status_code, 400)

        self.assert_order_unchanged()

    def test_unexpected_file_upload_rejected(self):

        response = self.client.post(
            self.action_url,
            self.action_data(
                attachment=SimpleUploadedFile(
                    "unexpected.txt",
                    b"Unexpected attachment",
                ),
            ),
        )

        self.assertEqual(response.status_code, 400)

        self.assert_order_unchanged()

    def test_action_query_parameters_rejected(self):

        response = self.client.post(
            self.action_url + "?action=cancel_order",
            self.action_data(),
        )

        self.assertEqual(response.status_code, 400)

        self.assert_order_unchanged()

    def test_invalid_and_missing_order_ids(self):

        for pk in (
            0,
            999999,
            9223372036854775808,
        ):

            with self.subTest(pk=pk):

                detail_url = reverse(
                    "catalog_management:order_detail",
                    kwargs={"pk": pk},
                )

                action_url = reverse(
                    "catalog_management:order_action",
                    kwargs={"pk": pk},
                )

                self.assertEqual(
                    self.client.get(detail_url).status_code,
                    404,
                )

                self.assertEqual(
                    self.client.post(
                        action_url,
                        self.action_data(),
                    ).status_code,
                    404,
                )

        self.assert_order_unchanged()

    def test_database_contention_returns_controlled_503(self):

        with patch(
            "catalog.order_management_views."
            "apply_order_action",
            side_effect=AccountIdentityBusyError(
                "Temporary database contention."
            ),
        ):

            response = self.client.post(
                self.action_url,
                self.action_data(),
            )

        self.assertEqual(response.status_code, 503)

        self.assertEqual(
            response.headers["Retry-After"],
            "2",
        )

        self.assertNotContains(
            response,
            "Traceback",
            status_code=503,
        )

        self.assert_order_unchanged()

    def test_search_and_combined_filters(self):

        for filters in (
            {"q": f"#{self.order.pk}"},
            {"q": self.customer.username},
            {"q": "Example Customer"},
            {"q": self.customer.email},
            {"payment_status": Order.PaymentStatus.PAID},
            {
                "payment_status": Order.PaymentStatus.PAID,
                "delivery_status": Order.DeliveryStatus.PENDING,
            },
        ):

            with self.subTest(filters=filters):

                response = self.client.get(
                    self.list_url,
                    filters,
                )

                self.assertEqual(
                    response.status_code,
                    200,
                )

                page = response.context["page_obj"]

                self.assertEqual(
                    [order.pk for order in page],
                    [self.order.pk],
                )

                self.assertEqual(
                    response.context["statistics"]["total_orders"],
                    2,
                )

    def test_sql_injection_search_is_inert(self):

        response = self.client.get(
            self.list_url,
            {"q": "' OR 1=1 --"},
        )

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            response.context["page_obj"].paginator.count,
            0,
        )

        self.assertEqual(Order.objects.count(), 2)

        self.assert_order_unchanged()

    def test_invalid_filters_rejected(self):

        for query in (
            "?status=invalid",
            "?status=placed&status=cancelled",
            "?user_id=123",
            "?page=0",
            "?page=999999",
            "?q=" + ("x" * 10000),
        ):

            with self.subTest(query=query[:80]):

                response = self.client.get(
                    self.list_url + query
                )

                self.assertEqual(
                    response.status_code,
                    400,
                )

                self.assertIsNone(
                    response.context["page_obj"]
                )

    def test_pagination_preserves_active_filters(self):

        Order.objects.bulk_create([
            Order(
                user=self.customer,
                total_amount=Decimal("0.00"),
            )
            for _ in range(20)
        ])

        response = self.client.get(
            self.list_url,
            {"q": self.customer.username},
        )

        self.assertEqual(response.status_code, 200)

        page = response.context["page_obj"]

        self.assertEqual(page.paginator.count, 21)

        self.assertEqual(len(page.object_list), 20)

        next_url = response.context["next_url"]

        parameters = parse_qs(
            urlsplit(next_url).query
        )

        self.assertEqual(
            parameters["q"],
            [self.customer.username],
        )

        self.assertEqual(parameters["page"], ["2"])

        response = self.client.get(
            self.list_url + next_url
        )

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            len(response.context["page_obj"].object_list),
            1,
        )

    def test_private_management_responses_not_cached(self):

        for url in (self.list_url, self.detail_url):

            response = self.client.get(url)

            self.assertEqual(response.status_code, 200)

            cache_control = response.headers[
                "Cache-Control"
            ]

            for directive in (
                "no-store",
                "no-cache",
                "private",
                "max-age=0",
            ):

                self.assertIn(
                    directive,
                    cache_control,
                )

    def test_administrator_updates_reach_customer_history(self):

        client, token = self.csrf_client()

        for action in (
            CONFIRM_ORDER,
            SCHEDULE_DELIVERY,
            START_DELIVERY,
            COMPLETE_DELIVERY,
        ):

            self.order.refresh_from_db()

            response = client.post(
                self.action_url,
                {
                    "action": action,
                    "expected_version": get_order_version(
                        self.order
                    ),
                    "csrfmiddlewaretoken": token,
                },
            )

            self.assertRedirects(
                response,
                self.detail_url,
                fetch_redirect_response=False,
            )

        self.order.refresh_from_db()

        self.assertEqual(
            self.order.delivery_status,
            Order.DeliveryStatus.COMPLETED,
        )

        self.assertEqual(
            self.audit_entries().count(),
            4,
        )

        self.client.force_login(self.customer)

        response = self.client.get(
            reverse("catalog:order_history")
        )

        self.assertEqual(response.status_code, 200)

        self.assertContains(response, "Completed")

        self.assertContains(response, "Confirmed")

        confirmation_url = reverse(
            "catalog:order_confirmation",
            kwargs={"order_id": self.order.pk},
        )

        response = self.client.get(confirmation_url)

        self.assertEqual(response.status_code, 200)

        self.assertContains(response, "Completed")

        # Administrative audit data must remain internal.
        self.assertNotContains(
            response,
            self.administrator.username,
        )

        # A different customer must not retrieve this order.
        self.client.force_login(self.other_customer)

        response = self.client.get(confirmation_url)

        self.assertEqual(response.status_code, 404)
