"""
Regression tests for customer-facing order presentation.

Verify persisted payment and delivery information,
historical compatibility, ownership and cache protection.
"""

from decimal import Decimal
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.shortcuts import resolve_url
from django.test import TestCase
from django.urls import reverse

from .models import (
    Category,
    CatalogItem,
    Order,
    OrderItem,
)


class OrderPresentationTests(TestCase):

    def setUp(self):

        self.user = get_user_model().objects.create_user(
            username="order_presentation_student",
        )

        self.other_user = get_user_model().objects.create_user(
            username="other_order_student",
        )

        self.category = Category.objects.create(
            name="Order Presentation",
            slug="order-presentation",
        )

        self.item = CatalogItem.objects.create(
            name="Career Preparation Service",
            slug="career-preparation-service",
            category=self.category,
            price=Decimal("15.00"),
            delivery_format="in_person",
            is_active=True,
            is_available=True,
        )

        self.client.force_login(self.user)

    def create_order(self, **overrides):

        data = {
            "user": self.user,
            "status": "placed",
            "total_amount": Decimal("15.00"),
            "payment_method": Order.PaymentMethod.CARD,
            "payment_status": Order.PaymentStatus.PAID,
            "delivery_method": Order.DeliveryMethod.IN_PERSON,
            "delivery_status": Order.DeliveryStatus.PENDING,
            "checkout_reference": uuid4(),
        }

        data.update(overrides)

        order = Order.objects.create(**data)

        OrderItem.objects.create(
            order=order,
            catalog_item=self.item,
            item_name=self.item.name,
            quantity=1,
            unit_price=order.total_amount,
            delivery_method=(
                Order.DeliveryMethod.NOT_RECORDED
                if order.checkout_reference is None
                else "in_person"
            ),
        )

        return order

    def confirmation_url(self, order):

        return reverse(
            "catalog:order_confirmation",
            args=[order.pk],
        )

    def assert_order_metadata(self, response, order):

        for value in (
            order.get_payment_method_display(),
            order.get_payment_status_display(),
            order.get_delivery_method_display(),
            order.get_delivery_status_display(),
        ):

            self.assertContains(response, value)

    def test_paid_card_confirmation(self):

        order = self.create_order()

        response = self.client.get(
            self.confirmation_url(order)
        )

        self.assertContains(
            response,
            "Payment accepted!",
        )

        self.assertContains(
            response,
            "No real money has been charged.",
        )

        self.assert_order_metadata(response, order)

        self.assertContains(
            response,
            self.item.name,
        )

        self.assertContains(
            response,
            "View My Orders",
        )

        self.assertContains(
            response,
            "15.00",
        )

    def test_cash_order_does_not_claim_card_acceptance(self):

        order = self.create_order(
            payment_method=Order.PaymentMethod.CASH,
            payment_status=Order.PaymentStatus.PENDING,
        )

        response = self.client.get(
            self.confirmation_url(order)
        )

        self.assertContains(
            response,
            "Your order has been placed!",
        )

        self.assertNotContains(
            response,
            "Payment accepted!",
        )

        self.assert_order_metadata(response, order)

    def test_free_order_does_not_claim_payment(self):

        order = self.create_order(
            total_amount=Decimal("0.00"),
            payment_method=Order.PaymentMethod.NOT_REQUIRED,
            payment_status=Order.PaymentStatus.NOT_REQUIRED,
        )

        response = self.client.get(
            self.confirmation_url(order)
        )

        self.assertContains(response, "Free")

        self.assertNotContains(
            response,
            "Payment accepted!",
        )

        self.assert_order_metadata(response, order)

    def test_legacy_order_remains_readable(self):

        order = self.create_order(
            payment_method=Order.PaymentMethod.NOT_RECORDED,
            payment_status=Order.PaymentStatus.NOT_RECORDED,
            delivery_method=Order.DeliveryMethod.NOT_RECORDED,
            delivery_status=Order.DeliveryStatus.NOT_RECORDED,
            checkout_reference=None,
        )

        response = self.client.get(
            self.confirmation_url(order)
        )

        self.assertContains(
            response,
            "Not Recorded",
        )

        self.assertNotContains(
            response,
            "Payment accepted!",
        )

        self.assert_order_metadata(response, order)

        self.assertContains(
            response,
            self.item.name,
        )

    def test_cancelled_order_has_no_success_heading(self):

        order = self.create_order(
            status="cancelled",
            delivery_status=Order.DeliveryStatus.CANCELLED,
        )

        response = self.client.get(
            self.confirmation_url(order)
        )

        self.assertContains(
            response,
            "Order Details",
        )

        self.assertContains(
            response,
            "tf-order__success-icon--neutral",
        )

        self.assertContains(
            response,
            "tf-order__state--danger",
        )

        self.assertNotContains(
            response,
            "Payment accepted!",
        )

        self.assertNotContains(
            response,
            "Your order has been placed!",
        )

        self.assert_order_metadata(response, order)

    def test_mixed_delivery_and_individual_service_formats(self):

        order = self.create_order(
            total_amount=Decimal("30.00"),
            delivery_method=Order.DeliveryMethod.MIXED,
        )

        first_line = order.items.get()
        first_line.unit_price = Decimal("15.00")
        first_line.save(update_fields=["unit_price"])

        second_item = CatalogItem.objects.create(
            name="Online Career Session",
            slug="online-career-session",
            category=self.category,
            price=Decimal("15.00"),
            delivery_format="online",
            is_active=True,
            is_available=True,
        )

        second_line = OrderItem.objects.create(
            order=order,
            catalog_item=second_item,
            item_name=second_item.name,
            quantity=1,
            unit_price=Decimal("15.00"),
            delivery_method="online",
        )

        response = self.client.get(
            self.confirmation_url(order)
        )

        self.assert_order_metadata(response, order)

        self.assertContains(
            response,
            first_line.get_delivery_method_display(),
        )

        self.assertContains(
            response,
            second_line.get_delivery_method_display(),
        )

        self.assertContains(
            response,
            second_item.name,
        )

        self.assertContains(response, "30.00")

    def test_order_history_contains_only_owned_orders(self):

        own_order = self.create_order()

        other_order = self.create_order(
            user=self.other_user,
        )

        other_order.items.update(
            item_name="PRIVATE OTHER CUSTOMER SERVICE"
        )

        response = self.client.get(
            reverse("catalog:order_history")
        )

        self.assertEqual(response.status_code, 200)

        self.assert_order_metadata(
            response,
            own_order,
        )

        self.assertContains(
            response,
            self.confirmation_url(own_order),
        )

        self.assertNotContains(
            response,
            self.confirmation_url(other_order),
        )

        self.assertNotContains(
            response,
            "PRIVATE OTHER CUSTOMER SERVICE",
        )

        self.assertEqual(
            list(response.context["orders"]),
            [own_order],
        )

    def test_another_users_order_confirmation_is_forbidden(self):

        order = self.create_order(
            user=self.other_user,
        )

        response = self.client.get(
            self.confirmation_url(order)
        )

        self.assertEqual(response.status_code, 404)

    def test_anonymous_users_cannot_access_order_pages(self):

        order = self.create_order()

        self.client.logout()

        for url in (
            self.confirmation_url(order),
            reverse("catalog:order_history"),
        ):

            with self.subTest(url=url):

                response = self.client.get(url)

                self.assertEqual(
                    response.status_code,
                    302,
                )

                self.assertTrue(
                    response.url.startswith(
                        resolve_url(settings.LOGIN_URL)
                    )
                )

    def test_private_order_pages_are_not_cacheable(self):

        order = self.create_order()

        for url in (
            self.confirmation_url(order),
            reverse("catalog:order_history"),
        ):

            with self.subTest(url=url):

                response = self.client.get(url)

                self.assertEqual(
                    response.status_code,
                    200,
                )

                cache_control = response.headers.get(
                    "Cache-Control",
                    "",
                )

                self.assertIn(
                    "no-store",
                    cache_control,
                )

                self.assertIn(
                    "no-cache",
                    cache_control,
                )

                self.assertIn(
                    "private",
                    cache_control,
                )

                self.assertIn(
                    "max-age=0",
                    cache_control,
                )
