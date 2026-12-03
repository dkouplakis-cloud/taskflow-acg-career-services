"""
Local academic card payment simulation.

Only explicitly supported demonstration credentials
are accepted. No external payment network is contacted.

Never persist, log or return submitted card credentials.
"""

import re
from datetime import date

from django.views.decorators.debug import sensitive_variables

from .checkout_service import CheckoutError
from .checkout_transaction import (
    CARD_SCENARIO_APPROVED,
    CARD_SCENARIO_DECLINED,
)


TEST_CARDHOLDER = "TEST CUSTOMER"
TEST_SECURITY_CODE = "123"

TEST_CARD_OUTCOMES = {
    "4242424242424242": CARD_SCENARIO_APPROVED,
    "4000000000000002": CARD_SCENARIO_DECLINED,
}


@sensitive_variables()
def evaluate_test_card(
    *,
    cardholder_name,
    card_number,
    expiry_date,
    security_code,
    today=None,
):
    """
    Validate demonstration credentials and return only
    the simulated payment outcome.

    No database, session or external API operations occur.
    """

    if (
        not isinstance(cardholder_name, str)
        or len(cardholder_name) > 40
        or cardholder_name.strip().upper() != TEST_CARDHOLDER
    ):
        raise CheckoutError(
            "Enter the supplied demonstration cardholder name."
        )

    if (
        not isinstance(card_number, str)
        or len(card_number) > 19
        or re.fullmatch(
            r"(?:[0-9]{16}|[0-9]{4}(?: [0-9]{4}){3})",
            card_number,
        ) is None
    ):
        raise CheckoutError(
            "Enter a valid demonstration card number."
        )

    normalized_number = card_number.replace(" ", "")

    outcome = TEST_CARD_OUTCOMES.get(
        normalized_number
    )

    if outcome is None:
        raise CheckoutError(
            "Only the supplied test cards are accepted. "
            "Do not enter real payment credentials."
        )

    if (
        not isinstance(expiry_date, str)
        or len(expiry_date) != 5
        or re.fullmatch(
            r"(?:0[1-9]|1[0-2])/[0-9]{2}",
            expiry_date,
        ) is None
    ):
        raise CheckoutError(
            "Enter a valid expiry date in MM/YY format."
        )

    month = int(expiry_date[:2])
    year = 2000 + int(expiry_date[3:])

    current_date = today if today is not None else date.today()

    if (year, month) < (
        current_date.year,
        current_date.month,
    ):
        raise CheckoutError(
            "The demonstration card has expired."
        )

    if (
        not isinstance(security_code, str)
        or security_code != TEST_SECURITY_CODE
    ):
        raise CheckoutError(
            "Enter the supplied demonstration security code."
        )

    return outcome
