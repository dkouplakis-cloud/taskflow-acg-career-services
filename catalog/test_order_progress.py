"""
Regression tests for customer-facing delivery progress.
"""

from decimal import Decimal
from uuid import uuid4

from django.test import SimpleTestCase

from .models import Order
from .order_lifecycle import get_order_progress


class OrderProgressTests(SimpleTestCase):

    def make_order(self, **overrides):

        fields = {
            "status": Order.OrderStatus.PLACED,
            "payment_method": Order.PaymentMethod.CARD,
            "payment_status": Order.PaymentStatus.PAID,
            "delivery_method": Order.DeliveryMethod.IN_PERSON,
            "delivery_status": Order.DeliveryStatus.PENDING,
            "total_amount": Decimal("45.00"),
            "checkout_reference": uuid4(),
        }

        fields.update(overrides)

        return Order(**fields)

    def test_all_five_progress_stages(self):

        cases = (
            ("placed", "pending", "placed", 0),
            ("confirmed", "pending", "confirmed", 1),
            ("confirmed", "scheduled", "scheduled", 2),
            ("confirmed", "in_progress", "in_progress", 3),
            ("confirmed", "completed", "completed", 4),
        )

        for status, delivery, stage, index in cases:

            with self.subTest(stage=stage):

                order = self.make_order(
                    status=status,
                    delivery_status=delivery,
                )

                progress = get_order_progress(order)

                self.assertEqual(
                    progress["current_stage"],
                    stage,
                )

                self.assertEqual(
                    len(progress["steps"]),
                    5,
                )

                self.assertEqual(
                    sum(
                        step["is_current"]
                        for step in progress["steps"]
                    ),
                    1,
                )

                self.assertTrue(
                    progress["steps"][index]["is_current"]
                )

                expected_states = (
                    ["complete"] * 5
                    if index == 4
                    else (
                        ["complete"] * index
                        + ["current"]
                        + ["upcoming"] * (4 - index)
                    )
                )

                self.assertEqual(
                    [
                        step["state"]
                        for step in progress["steps"]
                    ],
                    expected_states,
                )

                self.assertEqual(
                    progress["state"],
                    "completed" if index == 4 else "active",
                )

    def test_cancelled_order_has_no_misleading_progress(self):

        order = self.make_order(
            status=Order.OrderStatus.CANCELLED,
            delivery_status=Order.DeliveryStatus.CANCELLED,
        )

        progress = get_order_progress(order)

        self.assertEqual(
            progress["state"],
            "cancelled",
        )

        self.assertIsNone(progress["current_stage"])

        self.assertEqual(progress["steps"], ())

        self.assertIn(
            "cancelled",
            progress["heading"],
        )

        self.assertEqual(
            order.payment_status,
            Order.PaymentStatus.PAID,
        )

    def test_historical_order_is_untracked(self):

        order = self.make_order(
            checkout_reference=None,
            payment_method=Order.PaymentMethod.NOT_RECORDED,
            payment_status=Order.PaymentStatus.NOT_RECORDED,
            delivery_method=Order.DeliveryMethod.NOT_RECORDED,
            delivery_status=Order.DeliveryStatus.NOT_RECORDED,
        )

        progress = get_order_progress(order)

        self.assertEqual(progress["state"], "untracked")
        self.assertIsNone(progress["current_stage"])
        self.assertEqual(progress["steps"], ())

    def test_inconsistent_orders_do_not_show_progress(self):

        cases = (
            {"delivery_status": "completed"},
            {"delivery_status": "cancelled"},
            {"status": "cancelled"},
            {"status": "invalid"},
            {"delivery_status": "invalid"},
            {"payment_status": "failed"},
            {"delivery_method": "not_recorded"},
            {"total_amount": Decimal("-10.00")},
            {
                "status": "confirmed",
                "delivery_status": "completed",
                "payment_method": "cash",
                "payment_status": "pending",
            },
        )

        for overrides in cases:

            with self.subTest(overrides=overrides):

                progress = get_order_progress(
                    self.make_order(**overrides)
                )

                self.assertEqual(
                    progress["state"],
                    "untracked",
                )

                self.assertEqual(
                    progress["steps"],
                    (),
                )

    def test_pending_cash_payment_can_have_active_delivery(self):

        order = self.make_order(
            status=Order.OrderStatus.CONFIRMED,
            delivery_status=Order.DeliveryStatus.IN_PROGRESS,
            payment_method=Order.PaymentMethod.CASH,
            payment_status=Order.PaymentStatus.PENDING,
        )

        progress = get_order_progress(order)

        self.assertEqual(progress["state"], "active")

        self.assertEqual(
            progress["current_stage"],
            "in_progress",
        )

        self.assertEqual(
            progress["steps"][-1]["state"],
            "upcoming",
        )

    def test_free_completed_order_is_supported(self):

        order = self.make_order(
            total_amount=Decimal("0.00"),
            status=Order.OrderStatus.CONFIRMED,
            payment_method=Order.PaymentMethod.NOT_REQUIRED,
            payment_status=Order.PaymentStatus.NOT_REQUIRED,
            delivery_status=Order.DeliveryStatus.COMPLETED,
        )

        progress = get_order_progress(order)

        self.assertEqual(
            progress["state"],
            "completed",
        )

        self.assertTrue(
            all(
                step["state"] == "complete"
                for step in progress["steps"]
            )
        )

    def test_progress_does_not_modify_order(self):

        order = self.make_order()

        original_fields = order.__dict__.copy()

        get_order_progress(order)

        self.assertEqual(
            order.__dict__,
            original_fields,
        )

    def test_progress_results_are_independent(self):

        order = self.make_order()

        first = get_order_progress(order)

        first["steps"][0]["label"] = "Modified"

        second = get_order_progress(order)

        self.assertEqual(
            second["steps"][0]["label"],
            "Order placed",
        )
