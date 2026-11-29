
"""
Rating input validation for TaskFlow.

Restrict catalogue ratings to explicitly permitted
scores before passing them to the persistence service.
"""

from django import forms


# Shared rating choices for validation and presentation.
RATING_CHOICES = (
    (1, "Poor"),
    (2, "Fair"),
    (3, "Good"),
    (4, "Very good"),
    (5, "Excellent"),
)


class CatalogRatingForm(forms.Form):
    """
    Validate a user's catalogue rating.

    Account and catalogue item identifiers are intentionally
    excluded. These must be resolved securely by the server.
    """

    score = forms.TypedChoiceField(
        label="Your rating",
        choices=RATING_CHOICES,
        coerce=int,
        required=True,
        widget=forms.RadioSelect,
        error_messages={
            "required": "Please select a rating.",
            "invalid_choice": (
                "Select a valid rating between 1 and 5."
            ),
        },
    )

    def clean_score(self):
        """
        Reject ambiguous submissions containing
        multiple values for the same rating field.
        """

        if hasattr(self.data, "getlist"):
            submitted_values = self.data.getlist(
                self.add_prefix("score")
            )

            if len(submitted_values) != 1:
                raise forms.ValidationError(
                    "Submit exactly one rating.",
                    code="multiple_scores",
                )

        return self.cleaned_data["score"]