
/**
 * TASKFLOW | ACG CAREER SERVICES
 *
 * Asynchronous catalogue rating management.
 *
 * Submit ratings securely without refreshing the page.
 * Keep selected and persisted ratings separate, prevent
 * duplicate requests, and provide accessible feedback.
 */

const initializeCatalogRating = () => {
    const panel = document.querySelector(".tf-rating");

    // Anonymous visitors do not have a rating form.
    if (!panel) {
        return;
    }

    const form = panel.querySelector("[data-rating-form]");

    if (!form) {
        return;
    }

    // Retrieve the controls and dynamic interface elements.
    const inputs = Array.from(
        form.querySelectorAll('input[name="score"]')
    );

    const fieldset = form.querySelector(
        ".tf-rating__fieldset"
    );

    const selection = form.querySelector(
        "[data-rating-selection]"
    );

    const savedRating = form.querySelector(
        "[data-rating-saved]"
    );

    const submitButton = form.querySelector(
        "[data-rating-submit]"
    );

    const feedback = form.querySelector(
        "[data-rating-feedback]"
    );

    const average = panel.querySelector(
        "[data-rating-average]"
    );

    const count = panel.querySelector(
        "[data-rating-count]"
    );

    const csrfInput = form.querySelector(
        'input[name="csrfmiddlewaretoken"]'
    );

    // Avoid initialization when required markup is missing.
    if (
        inputs.length !== 5 ||
        !fieldset ||
        !selection ||
        !savedRating ||
        !submitButton ||
        !feedback ||
        !average ||
        !count ||
        !csrfInput
    ) {
        return;
    }

    let isSubmitting = false;

    const getSelectedInput = () => {
        return inputs.find((input) => input.checked);
    };

    // The initially checked input represents the score
    // previously persisted by the Django backend.
    let savedScore = Number(
        getSelectedInput()?.value || 0
    );

    /**
     * Display feedback using textContent rather than
     * inserting potentially unsafe HTML into the page.
     */
    const showFeedback = (message, state) => {
        feedback.textContent = message;
        feedback.dataset.state = state;
    };

    const clearFeedback = () => {
        feedback.textContent = "";
        delete feedback.dataset.state;
    };

    /**
     * Synchronize the interface with the current
     * radio-button selection and saved rating.
     */
    const updateSelection = () => {
        const input = getSelectedInput();

        selection.textContent = input
            ? `${input.value}/5 — ${input.dataset.ratingLabel}`
            : "Select your rating";

        savedRating.textContent = savedScore
            ? `Your saved rating: ${savedScore}/5`
            : "You have not rated this service yet.";

        submitButton.disabled = isSubmitting || !input;

        submitButton.textContent = isSubmitting
            ? "Saving your rating..."
            : savedScore
                ? "Update my rating"
                : "Submit my rating";
    };

    /**
     * Disable interaction while a request is pending.
     * This prevents overlapping submissions.
     */
    const setSubmitting = (state) => {
        isSubmitting = state;
        fieldset.disabled = state;

        form.setAttribute(
            "aria-busy",
            String(state)
        );

        updateSelection();
    };

    /**
     * Validate the successful server response before
     * updating the displayed rating statistics.
     */
    const isValidRatingResponse = (data, submittedScore) => {
        const rating = data?.rating;

        return (
            data?.success === true &&
            rating !== null &&
            typeof rating === "object" &&
            Number.isInteger(rating.user_score) &&
            rating.user_score >= 1 &&
            rating.user_score <= 5 &&
            rating.user_score === submittedScore &&
            Number.isFinite(rating.average) &&
            rating.average >= 1 &&
            rating.average <= 5 &&
            Number.isInteger(rating.count) &&
            rating.count >= 1
        );
    };

    /**
     * Apply confirmed database values returned by Django.
     */
    const updateRatingStatistics = (rating) => {
        savedScore = rating.user_score;

        average.textContent = rating.average.toFixed(1);

        const ratingWord = rating.count === 1
            ? "rating"
            : "ratings";

        count.textContent =
            `Based on ${rating.count} community ${ratingWord}`;
    };

    /**
     * Update the selection label when the user changes
     * the rating using a mouse, touch or keyboard.
     */
    inputs.forEach((input) => {
        input.addEventListener("change", () => {
            clearFeedback();
            updateSelection();
        });
    });

    /**
     * Submit the selected rating to the protected
     * Django endpoint without navigating away.
     */
    form.addEventListener("submit", async (event) => {
        event.preventDefault();

        if (isSubmitting) {
            return;
        }

        const selectedInput = getSelectedInput();

        if (!selectedInput) {
            showFeedback(
                "Please select a rating between 1 and 5.",
                "error"
            );

            return;
        }

        const submittedScore = Number(selectedInput.value);

        // Client-side validation supplements, but never
        // replaces, Django's server-side validation.
        if (
            !Number.isInteger(submittedScore) ||
            submittedScore < 1 ||
            submittedScore > 5
        ) {
            showFeedback(
                "Please select a valid rating.",
                "error"
            );

            return;
        }

        // Capture the form data before disabling controls.
        // Disabled form controls are excluded from FormData.
        const formData = new FormData(form);

        clearFeedback();
        setSubmitting(true);

        // Bound the request duration so the interface
        // cannot remain disabled indefinitely.
        const controller = new AbortController();

        const timeout = window.setTimeout(
            () => controller.abort(),
            15000
        );

        try {
            const response = await fetch(form.action, {
                method: "POST",
                credentials: "same-origin",
                mode: "same-origin",
                redirect: "error",

                headers: {
                    "Accept": "application/json",
                    "X-CSRFToken": csrfInput.value,
                },

                body: formData,
                signal: controller.signal,
            });

            // Middleware may return an HTML error page
            // instead of the expected JSON response.
            const contentType =
                response.headers.get("content-type") || "";

            let data = null;

            if (contentType.includes("application/json")) {
                data = await response.json();
            }

            if (!response.ok) {
                let message =
                    "Unable to save your rating. Please try again.";

                if (typeof data?.message === "string") {
                    message = data.message;
                } else if (response.status === 403) {
                    message =
                        "Your request was rejected. Refresh the " +
                        "page or sign in again.";
                } else if (response.status === 404) {
                    message =
                        "This career service is no longer available.";
                } else if (response.status === 503) {
                    message =
                        "The rating service is temporarily busy. " +
                        "Please try again.";
                }

                showFeedback(message, "error");

                return;
            }

            // Reject incomplete or unexpected responses.
            if (!isValidRatingResponse(data, submittedScore)) {
                showFeedback(
                    "Unable to confirm your saved rating. " +
                    "Refresh the page to check its current state.",
                    "error"
                );

                return;
            }

            // Update only after successful server confirmation.
            updateRatingStatistics(data.rating);

            showFeedback(
                data.created
                    ? "Your rating has been submitted."
                    : "Your rating has been updated.",
                "success"
            );

        } catch (error) {
            // A network failure does not prove that the
            // server failed to commit the rating.
            const message = error.name === "AbortError"
                ? "The request timed out. Refresh the page " +
                  "to check whether your rating was saved."
                : "Unable to confirm your rating. Check your " +
                  "connection and refresh the page.";

            showFeedback(message, "error");

        } finally {
            window.clearTimeout(timeout);

            // Restore controls after success or failure.
            setSubmitting(false);
        }
    });

    // Restore the correct selection and button state
    // when the page first loads.
    updateSelection();
};


// Initialize the catalogue rating component.
initializeCatalogRating();