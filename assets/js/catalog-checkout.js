/**
 * TaskFlow | ACG Career Services
 *
 * Progressive enhancement for demonstration payment controls.
 * All authoritative validation remains server-side.
 */

const checkoutForm = document.querySelector(
    ".tf-checkout__form"
);

if (checkoutForm) {
    const paymentOptions = checkoutForm.querySelectorAll(
        'input[name="payment_method"]'
    );

    const cardEntry = checkoutForm.querySelector(
        ".tf-checkout__card-entry"
    );

    const submitButton = checkoutForm.querySelector(
        ".tf-cart__checkout-button"
    );

    const cardInputs = cardEntry
        ? cardEntry.querySelectorAll("input")
        : [];

    // Payment credentials must not be retained when
    // the checkout page is left or restored.
    const clearCardFields = () => {
        cardInputs.forEach((input) => {
            input.value = "";
        });
    };

    // Numeric payment input formatting.
    // These controls improve usability only.
    // Server-side validation remains authoritative.

    const cardNumber = checkoutForm.querySelector(
        'input[name="card_number"]'
    );

    const expiryDate = checkoutForm.querySelector(
        'input[name="expiry_date"]'
    );

    const securityCode = checkoutForm.querySelector(
        'input[name="security_code"]'
    );

    const formatNumericInput = (
        input,
        maxDigits,
        formatter
    ) => {
        if (!input) {
            return;
        }

        const applyFormatting = (event) => {
            if (event.isComposing) {
                return;
            }

            const original = input.value;

            const cursor =
                input.selectionStart ?? original.length;

            const digitsBeforeCursor = original
                .slice(0, cursor)
                .replace(/[^0-9]/g, "")
                .length;

            const digits = original
                .replace(/[^0-9]/g, "")
                .slice(0, maxDigits);

            const formatted = formatter(
                digits,
                event.inputType || ""
            );

            if (original === formatted) {
                return;
            }

            input.value = formatted;

            if (cursor === original.length) {
                input.setSelectionRange(
                    formatted.length,
                    formatted.length
                );

                return;
            }

            let position = 0;
            let digitCount = 0;

            while (
                position < formatted.length &&
                digitCount < digitsBeforeCursor
            ) {
                if (/[0-9]/.test(formatted[position])) {
                    digitCount += 1;
                }

                position += 1;
            }

            input.setSelectionRange(position, position);
        };

        input.addEventListener(
            "input",
            applyFormatting
        );

        input.addEventListener(
            "compositionend",
            applyFormatting
        );
    };

    formatNumericInput(
        cardNumber,
        16,
        (digits) => (
            digits.match(/.{1,4}/g) || []
        ).join(" ")
    );

    formatNumericInput(
        expiryDate,
        4,
        (digits, inputType) => {
            const deleting = inputType.startsWith("delete");

            if (
                digits.length > 2 ||
                (digits.length === 2 && !deleting)
            ) {
                return (
                    digits.slice(0, 2) +
                    "/" +
                    digits.slice(2)
                );
            }

            return digits;
        }
    );

    formatNumericInput(
        securityCode,
        3,
        (digits) => digits
    );

    if (expiryDate) {
        expiryDate.setAttribute("inputmode", "numeric");
    }

    const updatePaymentInterface = ({
        preserveErrors = false,
        clearInactiveFields = false,
    } = {}) => {
        const selectedPayment = checkoutForm.querySelector(
            'input[name="payment_method"]:checked'
        );

        const isCardPayment =
            selectedPayment?.value === "card";

        if (cardEntry) {
            const hasFieldErrors = Boolean(
                cardEntry.querySelector(".errorlist")
            );

            const showCardEntry =
                isCardPayment ||
                (preserveErrors && hasFieldErrors);

            cardEntry.hidden = !showCardEntry;

            cardInputs.forEach((input) => {
                if (clearInactiveFields && !isCardPayment) {
                    input.value = "";
                }

                input.disabled = !showCardEntry;
            });
        }

        if (submitButton) {
            const total = submitButton.dataset.checkoutTotal;

            submitButton.textContent =
                isCardPayment && total
                    ? `Pay ${total} & Place Order`
                    : "Place Order";
        }
    };

    paymentOptions.forEach((option) => {
        option.addEventListener("change", () => {
            updatePaymentInterface({
                clearInactiveFields: true,
            });
        });
    });

    clearCardFields();

    updatePaymentInterface({
        preserveErrors: true,
    });

    // Clear credentials before the document is discarded
    // or retained in the browser's back-forward cache.
    window.addEventListener("pagehide", clearCardFields);

    // Also clear credentials after initial display or
    // restoration from browser history.
    window.addEventListener("pageshow", () => {
        clearCardFields();

        updatePaymentInterface({
            preserveErrors: true,
        });
    });
}
