"""
Customer delivery tracking HTML and integration tests.
"""

from decimal import Decimal
from html.parser import HTMLParser
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from core.models import UserProfile

from .models import Order
from .order_lifecycle import (
    CANCEL_ORDER,
    COMPLETE_DELIVERY,
    CONFIRM_ORDER,
    SCHEDULE_DELIVERY,
    START_DELIVERY,
)
from .order_management_services import get_order_version


class TrackingHTMLParser(HTMLParser):
    """Extract actual tracking sections and stage attributes."""

    def __init__(self):

        super().__init__()

        self.trackers = []
        self.current = None

    def handle_starttag(self, tag, attrs):

        attributes = dict(attrs)

        classes = attributes.get("class", "").split()

        if tag == "section" and "tf-tracking" in classes:

            self.current = {
                "attributes": attributes,
                "steps": [],
                "heading_ids": [],
                "text": [],
            }

            self.trackers.append(self.current)

        elif self.current is not None:

            if tag == "li" and "data-stage" in attributes:

                self.current["steps"].append(attributes)

            if tag in ("h2", "h4"):

                self.current["heading_ids"].append(
                    attributes.get("id")
                )

    def handle_data(self, data):

        if self.current is not None:

            self.current["text"].append(data.strip())

    def handle_endtag(self, tag):

        if tag == "section":

            self.current = None


class OrderProgressHTMLTests(TestCase):

    STAGES = (
        "placed",
        "confirmed",
        "scheduled",
        "in_progress",
        "completed",
    )

    @classmethod
    def setUpTestData(cls):

        User = get_user_model()

        cls.customer = User.objects.create_user(
            username="tracking_customer",
        )

        cls.other_customer = User.objects.create_user(
            username="tracking_other_customer",
        )

        cls.administrator = User.objects.create_user(
            username="tracking_administrator",
        )

        UserProfile.objects.filter(
            user=cls.administrator
        ).update(role=UserProfile.Role.ADMIN)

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

    def setUp(self):

        self.client.force_login(self.customer)

        self.history_url = reverse(
            "catalog:order_history"
        )

        self.confirmation_url = reverse(
            "catalog:order_confirmation",
            kwargs={"order_id": self.order.pk},
        )

    def parse_trackers(self, response):

        self.assertEqual(response.status_code, 200)

        parser = TrackingHTMLParser()

        parser.feed(response.content.decode())

        parser.close()

        return parser.trackers

    def trackers_for_order(self):

        trackers = []

        for url in (
            self.confirmation_url,
            self.history_url,
        ):

            response = self.client.get(url)

            matching = [
                tracker
                for tracker in self.parse_trackers(response)
                if tracker["attributes"].get(
                    "aria-labelledby"
                ) == f"delivery-progress-{self.order.pk}"
            ]

            self.assertEqual(len(matching), 1)

            tracker = matching[0]

            self.assertEqual(
                tracker["heading_ids"],
                [f"delivery-progress-{self.order.pk}"],
            )

            trackers.append(tracker)

        return trackers

    def assert_progress_stage(self, index):

        for tracker in self.trackers_for_order():

            expected_state = (
                "completed" if index == 4 else "active"
            )

            self.assertEqual(
                tracker["attributes"]["data-progress-state"],
                expected_state,
            )

            steps = tracker["steps"]

            self.assertEqual(
                [step["data-stage"] for step in steps],
                list(self.STAGES),
            )

            current = [
                step["data-stage"]
                for step in steps
                if step.get("aria-current") == "step"
            ]

            self.assertEqual(
                current,
                [self.STAGES[index]],
            )

            for position, step in enumerate(steps):

                if index == 4 or position < index:

                    expected = "complete"

                elif position == index:

                    expected = "current"

                else:

                    expected = "upcoming"

                classes = step["class"].split()

                self.assertIn(
                    f"tf-tracking__step--{expected}",
                    classes,
                )

                state_classes = [
                    value
                    for value in classes
                    if value.startswith(
                        "tf-tracking__step--"
                    )
                ]

                self.assertEqual(
                    len(state_classes),
                    1,
                )

    def assert_no_timeline(self, state, heading):

        for tracker in self.trackers_for_order():

            self.assertEqual(
                tracker["attributes"]["data-progress-state"],
                state,
            )

            self.assertEqual(tracker["steps"], [])

            self.assertIn(
                heading,
                " ".join(tracker["text"]),
            )

    def test_all_five_stages_render_on_both_pages(self):

        cases = (
            ("placed", "pending"),
            ("confirmed", "pending"),
            ("confirmed", "scheduled"),
            ("confirmed", "in_progress"),
            ("confirmed", "completed"),
        )

        for index, (status, delivery) in enumerate(cases):

            with self.subTest(stage=self.STAGES[index]):

                Order.objects.filter(
                    pk=self.order.pk
                ).update(
                    status=status,
                    delivery_status=delivery,
                )

                self.assert_progress_stage(index)

    def test_cancelled_order_has_no_timeline(self):

        Order.objects.filter(
            pk=self.order.pk
        ).update(
            status=Order.OrderStatus.CANCELLED,
            delivery_status=Order.DeliveryStatus.CANCELLED,
        )

        self.assert_no_timeline(
            "cancelled",
            "Your order has been cancelled",
        )

        self.order.refresh_from_db()

        self.assertEqual(
            self.order.payment_status,
            Order.PaymentStatus.PAID,
        )

    def test_historical_order_is_explicitly_untracked(self):

        Order.objects.filter(
            pk=self.order.pk
        ).update(
            checkout_reference=None,
            payment_method=Order.PaymentMethod.NOT_RECORDED,
            payment_status=Order.PaymentStatus.NOT_RECORDED,
            delivery_method=Order.DeliveryMethod.NOT_RECORDED,
            delivery_status=Order.DeliveryStatus.NOT_RECORDED,
        )

        self.assert_no_timeline(
            "untracked",
            "Delivery tracking unavailable",
        )

    def test_inconsistent_order_has_no_timeline(self):

        Order.objects.filter(
            pk=self.order.pk
        ).update(
            status=Order.OrderStatus.PLACED,
            delivery_status=Order.DeliveryStatus.COMPLETED,
        )

        self.assert_no_timeline(
            "untracked",
            "Delivery tracking unavailable",
        )

    def test_cash_and_free_order_progress(self):

        Order.objects.filter(
            pk=self.order.pk
        ).update(
            status=Order.OrderStatus.CONFIRMED,
            payment_method=Order.PaymentMethod.CASH,
            payment_status=Order.PaymentStatus.PENDING,
            delivery_status=Order.DeliveryStatus.IN_PROGRESS,
        )

        self.assert_progress_stage(3)

        Order.objects.filter(
            pk=self.order.pk
        ).update(
            total_amount=Decimal("0.00"),
            payment_method=Order.PaymentMethod.NOT_REQUIRED,
            payment_status=Order.PaymentStatus.NOT_REQUIRED,
            delivery_status=Order.DeliveryStatus.COMPLETED,
        )

        self.assert_progress_stage(4)

    def test_multiple_orders_have_unique_tracking_ids(self):

        second_order = Order.objects.create(
            user=self.customer,
            total_amount=Decimal("0.00"),
        )

        response = self.client.get(self.history_url)

        trackers = self.parse_trackers(response)

        self.assertEqual(len(trackers), 2)

        ids = [
            tracker["attributes"]["aria-labelledby"]
            for tracker in trackers
        ]

        self.assertCountEqual(
            ids,
            [
                f"delivery-progress-{self.order.pk}",
                f"delivery-progress-{second_order.pk}",
            ],
        )

        for tracker in trackers:

            self.assertIn(
                tracker["attributes"]["aria-labelledby"],
                tracker["heading_ids"],
            )

    def test_other_customer_cannot_access_tracking(self):

        self.client.force_login(self.other_customer)

        response = self.client.get(
            self.confirmation_url
        )

        self.assertEqual(response.status_code, 404)

        response = self.client.get(self.history_url)

        self.assertEqual(
            self.parse_trackers(response),
            [],
        )

    def test_anonymous_customer_cannot_access_tracking(self):

        self.client.logout()

        for url in (
            self.confirmation_url,
            self.history_url,
        ):

            response = self.client.get(url)

            self.assertEqual(response.status_code, 302)

    def test_admin_transitions_update_actual_tracking(self):

        admin_client = Client()

        admin_client.force_login(self.administrator)

        action_url = reverse(
            "catalog_management:order_action",
            kwargs={"pk": self.order.pk},
        )

        self.assert_progress_stage(0)

        for index, action in enumerate(
            (
                CONFIRM_ORDER,
                SCHEDULE_DELIVERY,
                START_DELIVERY,
                COMPLETE_DELIVERY,
            ),
            start=1,
        ):

            with self.subTest(action=action):

                self.order.refresh_from_db()

                response = admin_client.post(
                    action_url,
                    {
                        "action": action,
                        "expected_version": get_order_version(
                            self.order
                        ),
                    },
                )

                self.assertEqual(response.status_code, 302)

                self.assert_progress_stage(index)

    def test_admin_cancellation_updates_customer_tracking(self):

        admin_client = Client()

        admin_client.force_login(self.administrator)

        response = admin_client.post(
            reverse(
                "catalog_management:order_action",
                kwargs={"pk": self.order.pk},
            ),
            {
                "action": CANCEL_ORDER,
                "expected_version": get_order_version(
                    self.order
                ),
            },
        )

        self.assertEqual(response.status_code, 302)

        self.assert_no_timeline(
            "cancelled",
            "Your order has been cancelled",
        )

    def test_customer_tracking_is_read_only(self):

        original = Order.objects.filter(
            pk=self.order.pk
        ).values().get()

        self.trackers_for_order()

        current = Order.objects.filter(
            pk=self.order.pk
        ).values().get()

        self.assertEqual(original, current)
