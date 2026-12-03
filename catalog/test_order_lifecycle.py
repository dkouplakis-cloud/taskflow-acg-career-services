"""
Regression tests for controlled order lifecycle transitions.
"""

from decimal import Decimal
from uuid import uuid4

from django.test import SimpleTestCase

from .models import Order

from .order_lifecycle import (
    CANCEL_ORDER,
    COMPLETE_DELIVERY,
    CONFIRM_ORDER,
    RECORD_CASH_PAYMENT,
    SCHEDULE_DELIVERY,
    START_DELIVERY,
    OrderLifecycleError,
    get_available_order_actions,
    plan_order_transition,
)


class OrderLifecycleTests(SimpleTestCase):

    def make_order(self, **overrides):

        data = {
            "status": Order.OrderStatus.PLACED,
            "payment_method": Order.PaymentMethod.CARD,
            "payment_status": Order.PaymentStatus.PAID,
            "delivery_method": Order.DeliveryMethod.IN_PERSON,
            "delivery_status": Order.DeliveryStatus.PENDING,
            "total_amount": Decimal("45.00"),
            "checkout_reference": uuid4(),
        }

        data.update(overrides)

        return Order(**data)

    def test_placed_card_order_actions(self):

        order = self.make_order()

        self.assertEqual(
            get_available_order_actions(order),
            (CONFIRM_ORDER, CANCEL_ORDER),
        )

        self.assertEqual(
            plan_order_transition(order, CONFIRM_ORDER),
            {"status": Order.OrderStatus.CONFIRMED},
        )

    def test_confirmed_order_can_be_scheduled(self):

        order = self.make_order(
            status=Order.OrderStatus.CONFIRMED,
        )

        self.assertEqual(
            plan_order_transition(order, SCHEDULE_DELIVERY),
            {
                "delivery_status":
                    Order.DeliveryStatus.SCHEDULED
            },
        )

        with self.assertRaises(OrderLifecycleError):

            plan_order_transition(
                order,
                COMPLETE_DELIVERY,
            )

    def test_scheduled_delivery_can_start(self):

        order = self.make_order(
            status=Order.OrderStatus.CONFIRMED,
            delivery_status=Order.DeliveryStatus.SCHEDULED,
        )

        self.assertEqual(
            plan_order_transition(order, START_DELIVERY),
            {
                "delivery_status":
                    Order.DeliveryStatus.IN_PROGRESS
            },
        )

    def test_paid_delivery_can_be_completed(self):

        order = self.make_order(
            status=Order.OrderStatus.CONFIRMED,
            delivery_status=Order.DeliveryStatus.IN_PROGRESS,
        )

        self.assertEqual(
            plan_order_transition(order, COMPLETE_DELIVERY),
            {
                "delivery_status":
                    Order.DeliveryStatus.COMPLETED
            },
        )

    def test_unpaid_cash_delivery_cannot_complete(self):

        order = self.make_order(
            status=Order.OrderStatus.CONFIRMED,
            payment_method=Order.PaymentMethod.CASH,
            payment_status=Order.PaymentStatus.PENDING,
            delivery_status=Order.DeliveryStatus.IN_PROGRESS,
        )

        self.assertIn(
            RECORD_CASH_PAYMENT,
            get_available_order_actions(order),
        )

        with self.assertRaises(OrderLifecycleError):

            plan_order_transition(
                order,
                COMPLETE_DELIVERY,
            )

    def test_cash_payment_can_be_recorded(self):

        order = self.make_order(
            payment_method=Order.PaymentMethod.CASH,
            payment_status=Order.PaymentStatus.PENDING,
        )

        self.assertEqual(
            plan_order_transition(
                order,
                RECORD_CASH_PAYMENT,
            ),
            {
                "payment_status":
                    Order.PaymentStatus.PAID
            },
        )

        order.payment_status = Order.PaymentStatus.PAID

        with self.assertRaises(OrderLifecycleError):

            plan_order_transition(
                order,
                RECORD_CASH_PAYMENT,
            )

    def test_free_order_can_complete_without_payment(self):

        order = self.make_order(
            status=Order.OrderStatus.CONFIRMED,
            total_amount=Decimal("0.00"),
            payment_method=Order.PaymentMethod.NOT_REQUIRED,
            payment_status=Order.PaymentStatus.NOT_REQUIRED,
            delivery_status=Order.DeliveryStatus.IN_PROGRESS,
        )

        self.assertIn(
            COMPLETE_DELIVERY,
            get_available_order_actions(order),
        )

        self.assertNotIn(
            RECORD_CASH_PAYMENT,
            get_available_order_actions(order),
        )

    def test_terminal_orders_cannot_be_reopened(self):

        terminal_states = (
            (
                Order.OrderStatus.CONFIRMED,
                Order.DeliveryStatus.COMPLETED,
            ),
            (
                Order.OrderStatus.CANCELLED,
                Order.DeliveryStatus.CANCELLED,
            ),
        )

        for status, delivery_status in terminal_states:

            with self.subTest(status=status):

                order = self.make_order(
                    status=status,
                    delivery_status=delivery_status,
                )

                self.assertEqual(
                    get_available_order_actions(order),
                    (),
                )

                for action in (
                    CONFIRM_ORDER,
                    SCHEDULE_DELIVERY,
                    START_DELIVERY,
                    COMPLETE_DELIVERY,
                    RECORD_CASH_PAYMENT,
                    CANCEL_ORDER,
                ):

                    with self.assertRaises(
                        OrderLifecycleError
                    ):

                        plan_order_transition(
                            order,
                            action,
                        )

    def test_historical_order_is_read_only(self):

        order = self.make_order(
            checkout_reference=None,
            payment_method=Order.PaymentMethod.NOT_RECORDED,
            payment_status=Order.PaymentStatus.NOT_RECORDED,
            delivery_method=Order.DeliveryMethod.NOT_RECORDED,
            delivery_status=Order.DeliveryStatus.NOT_RECORDED,
        )

        self.assertEqual(
            get_available_order_actions(order),
            (),
        )

        with self.assertRaises(OrderLifecycleError):

            plan_order_transition(order, CANCEL_ORDER)

    def test_inconsistent_states_are_rejected(self):

        cases = (
            {"payment_status": Order.PaymentStatus.PENDING},
            {"delivery_status": Order.DeliveryStatus.SCHEDULED},
            {"total_amount": Decimal("-1.00")},
            {"total_amount": Decimal("NaN")},
            {"total_amount": Decimal("0.00")},
            {"status": "invalid"},
            {"delivery_method": "invalid"},
            {"delivery_status": "invalid"},
            {
                "status": Order.OrderStatus.CANCELLED,
                "delivery_status": Order.DeliveryStatus.PENDING,
            },
        )

        for overrides in cases:

            with self.subTest(overrides=overrides):

                order = self.make_order(**overrides)

                self.assertEqual(
                    get_available_order_actions(order),
                    (),
                )

                with self.assertRaises(
                    OrderLifecycleError
                ):

                    plan_order_transition(
                        order,
                        CONFIRM_ORDER,
                    )

    def test_invalid_or_tampered_actions_rejected(self):

        order = self.make_order()

        for action in (
            "",
            None,
            [],
            {},
            "force_paid",
            "change_total",
            "change_owner",
            RECORD_CASH_PAYMENT,
            COMPLETE_DELIVERY,
            START_DELIVERY,
            SCHEDULE_DELIVERY,
        ):

            with self.subTest(action=action):

                with self.assertRaises(
                    OrderLifecycleError
                ):

                    plan_order_transition(
                        order,
                        action,
                    )

    def test_cancellation_preserves_payment_history(self):

        order = self.make_order()

        original_reference = order.checkout_reference

        changes = plan_order_transition(
            order,
            CANCEL_ORDER,
        )

        self.assertEqual(
            changes,
            {
                "status": Order.OrderStatus.CANCELLED,
                "delivery_status":
                    Order.DeliveryStatus.CANCELLED,
            },
        )

        self.assertEqual(
            order.status,
            Order.OrderStatus.PLACED,
        )

        self.assertEqual(
            order.payment_status,
            Order.PaymentStatus.PAID,
        )

        self.assertEqual(
            order.total_amount,
            Decimal("45.00"),
        )

        self.assertEqual(
            order.checkout_reference,
            original_reference,
        )
