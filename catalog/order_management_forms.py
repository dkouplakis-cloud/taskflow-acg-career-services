"""
Validated forms for administrator order management.
"""

from datetime import datetime

from django import forms

from .models import Order
from .order_lifecycle import ACTION_LABELS


class StrictOrderManagementForm(forms.Form):
    """Reject unexpected or ambiguous submitted fields."""

    allowed_extra_fields = ()

    def clean(self):

        cleaned = super().clean()

        allowed = (
            set(self.fields)
            | set(self.allowed_extra_fields)
        )

        unexpected = set(self.data.keys()) - allowed

        duplicates = (
            hasattr(self.data, "getlist")
            and any(
                len(self.data.getlist(key)) != 1
                for key in self.data.keys()
            )
        )

        if unexpected or duplicates or self.files:

            self.add_error(
                None,
                "The submitted parameters are invalid.",
            )

        return cleaned


def _filter_choices(choices, label):

    return [("", label)] + list(choices)


class OrderManagementFilterForm(
    StrictOrderManagementForm
):
    """Validate order search and filtering parameters."""

    q = forms.CharField(
        required=False,
        max_length=150,
        label="Search orders",
        widget=forms.TextInput(
            attrs={
                "placeholder": (
                    "Order number, customer or email"
                ),
                "class": "form-control",
            }
        ),
    )

    status = forms.ChoiceField(
        required=False,
        label="Order status",
        choices=_filter_choices(
            Order.OrderStatus.choices,
            "All order statuses",
        ),
        widget=forms.Select(
            attrs={"class": "form-select"}
        ),
        error_messages={
            "invalid_choice": (
                "Select a valid order status."
            ),
        },
    )

    payment_status = forms.ChoiceField(
        required=False,
        label="Payment status",
        choices=_filter_choices(
            Order.PaymentStatus.choices,
            "All payment statuses",
        ),
        widget=forms.Select(
            attrs={"class": "form-select"}
        ),
        error_messages={
            "invalid_choice": (
                "Select a valid payment status."
            ),
        },
    )

    delivery_status = forms.ChoiceField(
        required=False,
        label="Delivery status",
        choices=_filter_choices(
            Order.DeliveryStatus.choices,
            "All delivery statuses",
        ),
        widget=forms.Select(
            attrs={"class": "form-select"}
        ),
        error_messages={
            "invalid_choice": (
                "Select a valid delivery status."
            ),
        },
    )

    page = forms.IntegerField(
        required=False,
        min_value=1,
        max_value=1000000,
        widget=forms.HiddenInput(),
    )


class OrderManagementActionForm(
    StrictOrderManagementForm
):
    """Validate a single administrator lifecycle action."""

    allowed_extra_fields = (
        "csrfmiddlewaretoken",
    )

    action = forms.ChoiceField(
        choices=tuple(ACTION_LABELS.items()),
        widget=forms.HiddenInput(),
        error_messages={
            "invalid_choice": (
                "Select a valid order action."
            ),
        },
    )

    expected_version = forms.CharField(
        required=True,
        max_length=64,
        strip=False,
        widget=forms.HiddenInput(),
        error_messages={
            "required": (
                "Refresh the order before continuing."
            ),
            "max_length": (
                "Refresh the order before continuing."
            ),
        },
    )

    def clean_expected_version(self):

        value = self.cleaned_data[
            "expected_version"
        ]

        try:

            parsed = datetime.fromisoformat(value)

        except (ValueError, OverflowError):

            raise forms.ValidationError(
                "Refresh the order before continuing."
            ) from None

        # Require the canonical format produced by
        # get_order_version() in the persistence service.
        if parsed.isoformat() != value:

            raise forms.ValidationError(
                "Refresh the order before continuing."
            )

        return value
