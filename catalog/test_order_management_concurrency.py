"""
Concurrent administrator order management regression.
"""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier
from uuid import uuid4

from django.contrib.admin.models import LogEntry
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.db import connections
from django.test import TransactionTestCase

from core.account_identity import AccountIdentityBusyError
from core.models import UserProfile

from .models import Order
from .order_lifecycle import (
    CANCEL_ORDER,
    CONFIRM_ORDER,
)
from .order_management_services import (
    StaleOrderError,
    apply_order_action,
    get_order_version,
)


class OrderManagementConcurrencyTests(TransactionTestCase):

    def setUp(self):

        User = get_user_model()

        self.admin_a = User.objects.create_user(
            username="concurrent_order_admin_a",
        )

        self.admin_b = User.objects.create_user(
            username="concurrent_order_admin_b",
        )

        for administrator in (
            self.admin_a,
            self.admin_b,
        ):

            administrator.profile.role = (
                UserProfile.Role.ADMIN
            )

            administrator.profile.save(
                update_fields=["role"],
            )

        self.customer = User.objects.create_user(
            username="concurrent_order_customer",
        )

        self.order = Order.objects.create(
            user=self.customer,
            status=Order.OrderStatus.PLACED,
            total_amount=Decimal("45.00"),
            payment_method=Order.PaymentMethod.CARD,
            payment_status=Order.PaymentStatus.PAID,
            delivery_method=Order.DeliveryMethod.IN_PERSON,
            delivery_status=Order.DeliveryStatus.PENDING,
            checkout_reference=uuid4(),
        )

    def test_conflicting_administrator_actions(self):

        order_id = self.order.pk

        version = get_order_version(self.order)

        original_reference = (
            self.order.checkout_reference
        )

        barrier = Barrier(2, timeout=10)

        User = get_user_model()

        def attempt(actor_id, action):

            try:

                actor = User.objects.get(pk=actor_id)

                barrier.wait()

                try:

                    apply_order_action(
                        actor=actor,
                        order_id=order_id,
                        action=action,
                        expected_version=version,
                    )

                    return ("updated", actor_id, action)

                except StaleOrderError:

                    return ("stale", actor_id, action)

                except AccountIdentityBusyError:

                    return ("busy", actor_id, action)

            finally:

                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as executor:

            first = executor.submit(
                attempt,
                self.admin_a.pk,
                CONFIRM_ORDER,
            )

            second = executor.submit(
                attempt,
                self.admin_b.pk,
                CANCEL_ORDER,
            )

            outcomes = [
                first.result(timeout=30),
                second.result(timeout=30),
            ]

        successful = [
            result
            for result in outcomes
            if result[0] == "updated"
        ]

        self.assertLessEqual(len(successful), 1)

        audit_entries = LogEntry.objects.filter(
            content_type=(
                ContentType.objects.get_for_model(Order)
            ),
            object_id=str(order_id),
        )

        self.assertEqual(
            audit_entries.count(),
            len(successful),
        )

        print(
            "\nConcurrent administrator outcomes:",
            [result[0] for result in outcomes],
        )

        # SQLite may reject both overlapping operations
        # because of temporary lock contention.
        # A controlled retry must then succeed exactly once.
        if not successful:

            self.order.refresh_from_db()

            self.assertEqual(
                get_order_version(self.order),
                version,
            )

            apply_order_action(
                actor=self.admin_a,
                order_id=order_id,
                action=CONFIRM_ORDER,
                expected_version=version,
            )

            winner_id = self.admin_a.pk
            winning_action = CONFIRM_ORDER

        else:

            _, winner_id, winning_action = successful[0]

        # Neither original submission may be reused
        # after a successful state change.
        for actor, action in (
            (self.admin_a, CONFIRM_ORDER),
            (self.admin_b, CANCEL_ORDER),
        ):

            with self.assertRaises(StaleOrderError):

                apply_order_action(
                    actor=actor,
                    order_id=order_id,
                    action=action,
                    expected_version=version,
                )

        self.order.refresh_from_db()

        if winning_action == CONFIRM_ORDER:

            self.assertEqual(
                self.order.status,
                Order.OrderStatus.CONFIRMED,
            )

            self.assertEqual(
                self.order.delivery_status,
                Order.DeliveryStatus.PENDING,
            )

        else:

            self.assertEqual(
                self.order.status,
                Order.OrderStatus.CANCELLED,
            )

            self.assertEqual(
                self.order.delivery_status,
                Order.DeliveryStatus.CANCELLED,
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
            self.order.checkout_reference,
            original_reference,
        )

        self.assertEqual(
            self.order.user_id,
            self.customer.pk,
        )

        self.assertEqual(audit_entries.count(), 1)

        self.assertEqual(
            audit_entries.get().user_id,
            winner_id,
        )

        print("Winning action:", winning_action)
        print("Final order status:", self.order.status)
        print("Final delivery status:", self.order.delivery_status)
        print("Final audit entry count:", audit_entries.count())
