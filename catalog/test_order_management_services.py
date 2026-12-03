"""
Database regression tests for administrator order actions.
"""

from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied
from django.test import TestCase

from core.models import UserProfile

from .models import Order
from .order_lifecycle import (
    CANCEL_ORDER,
    COMPLETE_DELIVERY,
    CONFIRM_ORDER,
    RECORD_CASH_PAYMENT,
    SCHEDULE_DELIVERY,
    START_DELIVERY,
    OrderLifecycleError,
)
from .order_management_services import (
    StaleOrderError,
    apply_order_action,
    get_order_version,
)


class OrderManagementServiceTests(TestCase):

    @classmethod
    def setUpTestData(cls):

        User = get_user_model()

        cls.administrator = User.objects.create_user(
            username="order_management_admin",
        )

        cls.administrator.profile.role = (
            UserProfile.Role.ADMIN
        )

        cls.administrator.profile.save(
            update_fields=["role"],
        )

        cls.customer = User.objects.create_user(
            username="order_management_customer",
        )

        cls.customer.profile.role = (
            UserProfile.Role.REGULAR
        )

        cls.customer.profile.save(
            update_fields=["role"],
        )

    def setUp(self):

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

    def apply(self, action, **overrides):

        data = {
            "actor": self.administrator,
            "order_id": self.order.pk,
            "action": action,
            "expected_version": get_order_version(
                self.order
            ),
        }

        data.update(overrides)

        return apply_order_action(**data)

    def audit_entries(self):

        return LogEntry.objects.filter(
            content_type=(
                ContentType.objects.get_for_model(Order)
            ),
            object_id=str(self.order.pk),
        )

    def assert_unchanged(self):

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

        self.assertFalse(
            self.audit_entries().exists()
        )

    def test_confirm_order_and_record_audit_entry(self):

        original_reference = (
            self.order.checkout_reference
        )

        updated = self.apply(CONFIRM_ORDER)

        self.order.refresh_from_db()

        self.assertEqual(
            updated.status,
            Order.OrderStatus.CONFIRMED,
        )

        self.assertEqual(
            self.order.status,
            Order.OrderStatus.CONFIRMED,
        )

        self.assertEqual(
            self.order.checkout_reference,
            original_reference,
        )

        self.assertEqual(
            self.order.user_id,
            self.customer.pk,
        )

        self.assertEqual(
            self.order.total_amount,
            Decimal("45.00"),
        )

        self.assertEqual(
            self.order.payment_status,
            Order.PaymentStatus.PAID,
        )

        entry = self.audit_entries().get()

        self.assertEqual(
            entry.user_id,
            self.administrator.pk,
        )

        self.assertEqual(
            entry.action_flag,
            CHANGE,
        )

        self.assertIn(
            "status: placed -> confirmed",
            entry.change_message,
        )

    def test_complete_order_lifecycle(self):

        for action in (
            CONFIRM_ORDER,
            SCHEDULE_DELIVERY,
            START_DELIVERY,
            COMPLETE_DELIVERY,
        ):

            self.order = self.apply(action)

        self.order.refresh_from_db()

        self.assertEqual(
            self.order.status,
            Order.OrderStatus.CONFIRMED,
        )

        self.assertEqual(
            self.order.delivery_status,
            Order.DeliveryStatus.COMPLETED,
        )

        self.assertEqual(
            self.audit_entries().count(),
            4,
        )

        with self.assertRaises(OrderLifecycleError):

            self.apply(CANCEL_ORDER)

        self.assertEqual(
            self.audit_entries().count(),
            4,
        )

    def test_regular_customer_cannot_update_order(self):

        with self.assertRaises(PermissionDenied):

            self.apply(
                CONFIRM_ORDER,
                actor=self.customer,
            )

        self.assert_unchanged()

    def test_superuser_flag_does_not_bypass_role(self):

        User = get_user_model()

        User.objects.filter(
            pk=self.customer.pk,
        ).update(
            is_staff=True,
            is_superuser=True,
        )

        self.customer.refresh_from_db()

        with self.assertRaises(PermissionDenied):

            self.apply(
                CONFIRM_ORDER,
                actor=self.customer,
            )

        self.assert_unchanged()

    def test_revoked_administrator_role_is_rejected(self):

        # Keep the existing Python user object stale.
        UserProfile.objects.filter(
            user_id=self.administrator.pk,
        ).update(
            role=UserProfile.Role.REGULAR,
        )

        with self.assertRaises(PermissionDenied):

            self.apply(CONFIRM_ORDER)

        self.assert_unchanged()

    def test_deactivated_administrator_is_rejected(self):

        get_user_model().objects.filter(
            pk=self.administrator.pk,
        ).update(
            is_active=False,
        )

        with self.assertRaises(PermissionDenied):

            self.apply(CONFIRM_ORDER)

        self.assert_unchanged()

    def test_stale_submission_cannot_change_order(self):

        original_version = get_order_version(
            self.order
        )

        self.order = self.apply(CONFIRM_ORDER)

        with self.assertRaises(StaleOrderError):

            self.apply(
                SCHEDULE_DELIVERY,
                expected_version=original_version,
            )

        self.order.refresh_from_db()

        self.assertEqual(
            self.order.delivery_status,
            Order.DeliveryStatus.PENDING,
        )

        self.assertEqual(
            self.audit_entries().count(),
            1,
        )

    def test_invalid_transition_does_not_change_database(self):

        for action in (
            COMPLETE_DELIVERY,
            SCHEDULE_DELIVERY,
            START_DELIVERY,
            RECORD_CASH_PAYMENT,
            "force_paid",
        ):

            with self.subTest(action=action):

                with self.assertRaises(OrderLifecycleError):

                    self.apply(action)

        self.assert_unchanged()

    def test_audit_failure_rolls_back_order_update(self):

        with patch(
            "catalog.order_management_services."
            "_record_order_change",
            side_effect=RuntimeError(
                "Simulated audit failure."
            ),
        ):

            with self.assertRaises(RuntimeError):

                self.apply(CONFIRM_ORDER)

        self.assert_unchanged()

    def test_cancelled_order_preserves_payment_record(self):

        updated = self.apply(CANCEL_ORDER)

        self.assertEqual(
            updated.status,
            Order.OrderStatus.CANCELLED,
        )

        self.assertEqual(
            updated.delivery_status,
            Order.DeliveryStatus.CANCELLED,
        )

        self.assertEqual(
            updated.payment_status,
            Order.PaymentStatus.PAID,
        )

        self.assertEqual(
            updated.total_amount,
            Decimal("45.00"),
        )

        self.assertEqual(
            self.audit_entries().count(),
            1,
        )

    def test_cash_payment_can_be_recorded_once(self):

        self.order.payment_method = (
            Order.PaymentMethod.CASH
        )

        self.order.payment_status = (
            Order.PaymentStatus.PENDING
        )

        self.order.save(
            update_fields=[
                "payment_method",
                "payment_status",
                "updated_at",
            ]
        )

        self.order = self.apply(
            RECORD_CASH_PAYMENT
        )

        self.assertEqual(
            self.order.payment_status,
            Order.PaymentStatus.PAID,
        )

        with self.assertRaises(OrderLifecycleError):

            self.apply(RECORD_CASH_PAYMENT)

        self.assertEqual(
            self.audit_entries().count(),
            1,
        )

    def test_historical_order_cannot_be_modified(self):

        self.order.checkout_reference = None

        self.order.save(
            update_fields=[
                "checkout_reference",
                "updated_at",
            ]
        )

        with self.assertRaises(OrderLifecycleError):

            self.apply(CONFIRM_ORDER)

        self.assert_unchanged()
