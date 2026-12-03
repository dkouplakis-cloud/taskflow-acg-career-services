"""
Server-side checkout form validation for TaskFlow.

Only demonstration payment credentials are accepted.
Pricing, delivery choices and payment outcomes are
validated using authoritative server-side information.
"""

from django import forms
from django.views.decorators.debug import sensitive_variables

from .checkout_service import CheckoutError
from .checkout_transaction import (
    get_allowed_delivery_methods,
    validate_delivery_methods,
    validate_payment,
)
from .models import CatalogItem, Order
from .payment_simulation import evaluate_test_card


CARD_FIELD_NAMES = (
    "cardholder_name",
    "card_number",
    "expiry_date",
    "security_code",
)


class NonEchoTextInput(forms.TextInput):
    """
    Prevent submitted card values from being redisplayed.
    """

    def format_value(self, value):
        return None


class CheckoutForm(forms.Form):

    checkout_reference = forms.RegexField(
        regex=(
            r"\A[0-9a-f]{8}-[0-9a-f]{4}-"
            r"4[0-9a-f]{3}-[89ab][0-9a-f]{3}-"
            r"[0-9a-f]{12}\Z"
        ),
        max_length=36,
        min_length=36,
        strip=False,
        widget=forms.HiddenInput(),
        error_messages={
            "invalid": "Your checkout reference is invalid.",
        },
    )

    payment_method = forms.ChoiceField(
        label="Payment method",
        widget=forms.RadioSelect(
            attrs={
                "class": "tf-checkout__payment-options",
            }
        ),
        error_messages={
            "invalid_choice": "Select a valid payment method.",
        },
    )

    cardholder_name = forms.CharField(
        label="Cardholder name",
        required=False,
        max_length=40,
        strip=False,
        widget=NonEchoTextInput(
            attrs={
                "class": "tf-checkout__select tf-checkout__card-input",
                "placeholder": "Test cardholder name",
                "autocomplete": "off",
                "spellcheck": "false",
            }
        ),
    )

    card_number = forms.CharField(
        label="Card number",
        required=False,
        max_length=19,
        strip=False,
        widget=NonEchoTextInput(
            attrs={
                "class": "tf-checkout__select tf-checkout__card-input",
                "placeholder": "0000 0000 0000 0000",
                "inputmode": "numeric",
                "autocomplete": "off",
                "spellcheck": "false",
            }
        ),
    )

    expiry_date = forms.CharField(
        label="Expiry date",
        required=False,
        max_length=5,
        strip=False,
        widget=NonEchoTextInput(
            attrs={
                "class": "tf-checkout__select tf-checkout__card-input",
                "placeholder": "MM/YY",
                "autocomplete": "off",
                "spellcheck": "false",
            }
        ),
    )

    security_code = forms.CharField(
        label="Security code (CVV)",
        required=False,
        max_length=3,
        strip=False,
        widget=forms.PasswordInput(
            render_value=False,
            attrs={
                "class": "tf-checkout__select tf-checkout__card-input",
                "placeholder": "CVV",
                "inputmode": "numeric",
                "autocomplete": "off",
            }
        ),
    )

    def __init__(
        self,
        *args,
        quote,
        checkout_reference=None,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)

        self.quote = quote
        self.delivery_field_names = {}

        if checkout_reference is not None:

            self.initial["checkout_reference"] = str(
                checkout_reference
            )

        methods = Order.PaymentMethod

        if quote["total_amount"] == 0:

            self.fields["payment_method"].choices = [
                (
                    methods.NOT_REQUIRED,
                    methods.NOT_REQUIRED.label,
                ),
            ]

            self.initial["payment_method"] = (
                methods.NOT_REQUIRED
            )

        else:

            self.fields["payment_method"].choices = [
                (methods.CASH, methods.CASH.label),
                (methods.CARD, methods.CARD.label),
            ]

        delivery_labels = dict(
            CatalogItem.DeliveryFormat.choices
        )

        for line in quote["lines"]:

            item = line["item"]
            item_id = str(item.pk)
            field_name = f"delivery_{item_id}"

            allowed_methods = get_allowed_delivery_methods(
                line["delivery_method"]
            )

            choices = [
                (method, delivery_labels[method])
                for method in allowed_methods
            ]

            if len(choices) > 1:

                choices.insert(
                    0,
                    ("", "Select a delivery method"),
                )

            self.fields[field_name] = forms.ChoiceField(
                label=f"Delivery for {item.name}",
                choices=choices,
                widget=forms.Select(
                    attrs={
                        "class": "tf-checkout__select",
                    }
                ),
                error_messages={
                    "invalid_choice": (
                        "Select an available delivery method."
                    ),
                },
            )

            self.delivery_field_names[item_id] = (
                field_name
            )

            if len(allowed_methods) == 1:

                self.initial[field_name] = (
                    allowed_methods[0]
                )

    @property
    def delivery_fields(self):

        return [
            self[field_name]
            for field_name in self.delivery_field_names.values()
        ]

    @property
    def card_fields(self):

        return [
            self[field_name]
            for field_name in CARD_FIELD_NAMES
        ]

    @sensitive_variables()
    def clean(self):

        cleaned = super().clean()

        # Reject unexpected and privileged POST parameters.

        allowed_fields = {
            self.add_prefix(name)
            for name in self.fields
        }

        allowed_fields.add("csrfmiddlewaretoken")

        unexpected_fields = (
            set(self.data.keys()) - allowed_fields
        )

        if unexpected_fields or self.files:

            self.add_error(
                None,
                "Unexpected checkout information was submitted.",
            )

        # Reject ambiguous repeated HTTP parameters.

        if hasattr(self.data, "getlist"):

            for field_name in allowed_fields:

                if len(self.data.getlist(field_name)) > 1:

                    self.add_error(
                        None,
                        "Duplicate checkout information was submitted.",
                    )

                    break

        # Extract card credentials and remove them from
        # cleaned_data before transaction processing.

        valid_card_fields = all(
            name in cleaned
            for name in CARD_FIELD_NAMES
        )

        card_values = {
            name: cleaned.pop(name, "")
            for name in CARD_FIELD_NAMES
        }

        payment_method = cleaned.get("payment_method")

        if payment_method is not None and valid_card_fields:

            outcome = ""
            payment_valid = True

            if payment_method == Order.PaymentMethod.CARD:

                missing_fields = [
                    name
                    for name, value in card_values.items()
                    if not value
                ]

                if missing_fields:

                    payment_valid = False

                    for name in missing_fields:

                        self.add_error(
                            name,
                            "Enter the required demonstration information.",
                        )

                else:

                    try:

                        outcome = evaluate_test_card(
                            **card_values
                        )

                    except CheckoutError as error:

                        self.add_error(None, str(error))
                        payment_valid = False

            elif any(card_values.values()):

                self.add_error(
                    "payment_method",
                    "Leave card details empty when not paying by card.",
                )

                payment_valid = False

            if payment_valid:

                try:

                    validate_payment(
                        self.quote["total_amount"],
                        payment_method,
                        outcome,
                    )

                except CheckoutError as error:

                    self.add_error(None, str(error))

                else:

                    # This is an internal server-derived value,
                    # not a customer-controlled form field.

                    cleaned["card_scenario"] = outcome

        # Validate all per-service delivery selections.

        if all(
            field_name in cleaned
            for field_name in self.delivery_field_names.values()
        ):

            selections = {
                item_id: cleaned[field_name]
                for item_id, field_name
                in self.delivery_field_names.items()
            }

            try:

                validated, _ = validate_delivery_methods(
                    self.quote,
                    selections,
                )

            except CheckoutError as error:

                self.add_error(None, str(error))

            else:

                cleaned["delivery_methods"] = validated

        return cleaned
