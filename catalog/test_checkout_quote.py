"""
Security and business logic regression tests for checkout quotes.

Verify strict cart validation, authoritative pricing,
monetary boundaries, and delivery compatibility.
"""

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase

from .cart import (
    MAX_DISTINCT_CHECKOUT_ITEMS,
    MAX_ITEM_ID,
)
from .checkout_service import (
    CheckoutError,
    MAX_ORDER_TOTAL,
    create_order_from_cart,
    get_checkout_quote,
)
from .models import Category, CatalogItem, Order, OrderItem


class CheckoutQuoteTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.category = Category.objects.create(
            name="Checkout Test Services",
            slug="checkout-test-services",
            is_active=True,
        )

        cls.user = get_user_model().objects.create_user(
            username="checkout_quote_student",
            password="CheckoutQuoteTest!2026",
        )

        cls.online_service = CatalogItem.objects.create(
            name="Online CV Review",
            slug="checkout-online-cv-review",
            description="Checkout regression fixture.",
            category=cls.category,
            image="catalog/items/checkout-test.jpg",
            price=Decimal("15.00"),
            delivery_format=CatalogItem.DeliveryFormat.ONLINE,
            is_active=True,
            is_available=True,
        )

        cls.in_person_service = CatalogItem.objects.create(
            name="Interview Preparation",
            slug="checkout-interview-preparation",
            description="Checkout regression fixture.",
            category=cls.category,
            image="catalog/items/checkout-test.jpg",
            price=Decimal("25.00"),
            delivery_format=CatalogItem.DeliveryFormat.IN_PERSON,
            is_active=True,
            is_available=True,
        )

    def assert_rejected_without_queries(self, cart):
        with self.assertNumQueries(0):
            with self.assertRaises(CheckoutError):
                get_checkout_quote(cart)

    def test_rejects_invalid_cart_structures(self):
        for cart in (None, [], (), "invalid", 123, True):
            with self.subTest(cart=cart):
                self.assert_rejected_without_queries(cart)

    def test_rejects_empty_cart(self):
        self.assert_rejected_without_queries({})

    def test_rejects_invalid_item_identifiers(self):
        invalid_identifiers = [
            "",
            "0",
            "-1",
            "+1",
            "01",
            "1.5",
            "1e2",
            " 1",
            "1 ",
            "1\n",
            "\u0661",
            "\uff11",
            str(MAX_ITEM_ID + 1),
            "9" * 10000,
            "1 OR 1=1",
            "1; DROP TABLE catalog_order;",
            1,
            True,
            None,
        ]

        for identifier in invalid_identifiers:
            with self.subTest(
                identifier=repr(identifier)[:80]
            ):
                self.assert_rejected_without_queries({
                    identifier: 1,
                })

    def test_rejects_invalid_quantities(self):
        item_id = str(self.online_service.pk)

        invalid_quantities = [
            0,
            -1,
            11,
            1000000,
            True,
            False,
            "1",
            "10",
            "",
            1.0,
            1.5,
            Decimal("1"),
            None,
            [],
            {},
        ]

        for quantity in invalid_quantities:
            with self.subTest(quantity=quantity):
                self.assert_rejected_without_queries({
                    item_id: quantity,
                })

    def test_rejects_excessive_distinct_services(self):
        cart = {
            str(number): 1
            for number in range(
                1,
                MAX_DISTINCT_CHECKOUT_ITEMS + 2,
            )
        }

        self.assert_rejected_without_queries(cart)

    def test_accepts_quantity_boundaries(self):
        item_id = str(self.online_service.pk)

        for quantity in (1, 10):
            with self.subTest(quantity=quantity):

                quote = get_checkout_quote({
                    item_id: quantity,
                })

                self.assertEqual(
                    quote["total_quantity"],
                    quantity,
                )

                self.assertEqual(
                    quote["total_amount"],
                    Decimal("15.00") * quantity,
                )

    def test_calculates_authoritative_prices(self):
        quote = get_checkout_quote({
            str(self.online_service.pk): 2,
            str(self.in_person_service.pk): 3,
        })

        self.assertEqual(
            quote["total_amount"],
            Decimal("105.00"),
        )

        self.assertEqual(
            quote["total_quantity"],
            5,
        )

        self.assertEqual(
            len(quote["lines"]),
            2,
        )

    def test_uses_current_database_price(self):
        CatalogItem.objects.filter(
            pk=self.online_service.pk
        ).update(price=Decimal("19.50"))

        quote = get_checkout_quote({
            str(self.online_service.pk): 2,
        })

        self.assertEqual(
            quote["total_amount"],
            Decimal("39.00"),
        )

    def test_single_delivery_format(self):
        quote = get_checkout_quote({
            str(self.online_service.pk): 1,
        })

        self.assertEqual(
            quote["delivery_method"],
            Order.DeliveryMethod.ONLINE,
        )

        self.assertEqual(
            quote["lines"][0]["delivery_method"],
            CatalogItem.DeliveryFormat.ONLINE,
        )

    def test_mixed_delivery_formats(self):
        quote = get_checkout_quote({
            str(self.online_service.pk): 1,
            str(self.in_person_service.pk): 1,
        })

        self.assertEqual(
            quote["delivery_method"],
            Order.DeliveryMethod.MIXED,
        )

        self.assertEqual(
            {
                line["delivery_method"]
                for line in quote["lines"]
            },
            {
                CatalogItem.DeliveryFormat.ONLINE,
                CatalogItem.DeliveryFormat.IN_PERSON,
            },
        )

    def test_rejects_missing_service(self):
        with self.assertRaises(CheckoutError):
            get_checkout_quote({
                str(MAX_ITEM_ID): 1,
            })

    def test_rejects_unavailable_service(self):
        CatalogItem.objects.filter(
            pk=self.online_service.pk
        ).update(is_available=False)

        with self.assertRaises(CheckoutError):
            get_checkout_quote({
                str(self.online_service.pk): 1,
                str(self.in_person_service.pk): 1,
            })

    def test_rejects_inactive_service(self):
        CatalogItem.objects.filter(
            pk=self.online_service.pk
        ).update(is_active=False)

        with self.assertRaises(CheckoutError):
            get_checkout_quote({
                str(self.online_service.pk): 1,
            })

    def test_rejects_inactive_category(self):
        Category.objects.filter(
            pk=self.category.pk
        ).update(is_active=False)

        with self.assertRaises(CheckoutError):
            get_checkout_quote({
                str(self.online_service.pk): 1,
            })

    def test_rejects_invalid_delivery_format(self):
        CatalogItem.objects.filter(
            pk=self.online_service.pk
        ).update(delivery_format="invalid")

        with self.assertRaisesMessage(
            CheckoutError,
            "invalid delivery format",
        ):
            get_checkout_quote({
                str(self.online_service.pk): 1,
            })

    def test_accepts_free_service(self):
        CatalogItem.objects.filter(
            pk=self.online_service.pk
        ).update(price=Decimal("0.00"))

        quote = get_checkout_quote({
            str(self.online_service.pk): 1,
        })

        self.assertEqual(
            quote["total_amount"],
            Decimal("0.00"),
        )

    def test_rejects_order_total_overflow(self):
        services = [
            CatalogItem.objects.create(
                name=f"High Value Test Service {index}",
                slug=f"checkout-high-value-{index}",
                description="Monetary boundary fixture.",
                category=self.category,
                image="catalog/items/checkout-test.jpg",
                price=Decimal("999999.99"),
                is_active=True,
                is_available=True,
            )
            for index in range(11)
        ]

        valid_cart = {
            str(service.pk): 10
            for service in services[:10]
        }

        quote = get_checkout_quote(valid_cart)

        self.assertEqual(
            quote["total_amount"],
            Decimal("99999999.00"),
        )

        self.assertLessEqual(
            quote["total_amount"],
            MAX_ORDER_TOTAL,
        )

        excessive_cart = {
            str(service.pk): 10
            for service in services
        }

        with self.assertRaisesMessage(
            CheckoutError,
            "maximum permitted total",
        ):
            get_checkout_quote(excessive_cart)

    def test_quote_does_not_create_orders(self):
        initial_orders = Order.objects.count()
        initial_items = OrderItem.objects.count()

        get_checkout_quote({
            str(self.online_service.pk): 1,
        })

        self.assertEqual(
            Order.objects.count(),
            initial_orders,
        )

        self.assertEqual(
            OrderItem.objects.count(),
            initial_items,
        )

    def test_invalid_checkout_creates_no_records(self):
        initial_orders = Order.objects.count()
        initial_items = OrderItem.objects.count()

        with self.assertRaises(CheckoutError):
            create_order_from_cart(
                self.user,
                {
                    str(self.online_service.pk): 1,
                    "1 OR 1=1": 1,
                },
            )

        self.assertEqual(
            Order.objects.count(),
            initial_orders,
        )

        self.assertEqual(
            OrderItem.objects.count(),
            initial_items,
        )
