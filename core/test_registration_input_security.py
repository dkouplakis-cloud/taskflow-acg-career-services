"""
Security regression tests for bounded registration inputs.
"""

from django.test import TestCase

from core.forms import StudentRegistrationForm


class RegistrationInputSecurityTests(TestCase):

    def valid_data(self):

        return {
            "username": "registration_security_test",
            "first_name": "Test",
            "last_name": "Student",
            "email": "registration@example.com",
            "password1": "A7!mQ2#zK9$xP4@v",
            "password2": "A7!mQ2#zK9$xP4@v",
        }

    def assert_length_error(self, form, field_name):

        self.assertFalse(form.is_valid())

        self.assertIn(
            "max_length",
            [
                error.code
                for error in form.errors.as_data()[field_name]
            ],
        )

    def test_username_at_maximum_length_is_accepted(self):

        data = self.valid_data()
        data["username"] = "a" * 150

        form = StudentRegistrationForm(data)

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(len(form.cleaned_data["username"]), 150)

    def test_username_above_maximum_length_is_rejected(self):

        data = self.valid_data()
        data["username"] = "a" * 151

        self.assert_length_error(
            StudentRegistrationForm(data),
            "username",
        )

    def test_three_thousand_word_username_is_rejected(self):

        data = self.valid_data()
        data["username"] = " ".join(["student"] * 3000)

        self.assertEqual(len(data["username"].split()), 3000)

        self.assert_length_error(
            StudentRegistrationForm(data),
            "username",
        )

    def test_email_at_maximum_length_is_accepted(self):

        data = self.valid_data()

        data["email"] = (
            "a" * 64
            + "@"
            + "b" * 63
            + "."
            + "c" * 63
            + "."
            + "d" * 61
        )

        self.assertEqual(len(data["email"]), 254)

        form = StudentRegistrationForm(data)

        self.assertTrue(form.is_valid(), form.errors)

    def test_email_above_maximum_length_is_rejected(self):

        data = self.valid_data()

        data["email"] = (
            "a" * 64
            + "@"
            + "b" * 63
            + "."
            + "c" * 63
            + "."
            + "d" * 62
        )

        self.assertEqual(len(data["email"]), 255)

        self.assert_length_error(
            StudentRegistrationForm(data),
            "email",
        )

    def test_password_at_maximum_length_is_preserved(self):

        data = self.valid_data()

        password = (
            " "
            + "A7!mQ2#z" * 15
            + "Aa7!Zx"
            + " "
        )

        self.assertEqual(len(password), 128)

        data["password1"] = password
        data["password2"] = password

        form = StudentRegistrationForm(data)

        self.assertTrue(form.is_valid(), form.errors)

        self.assertEqual(
            form.cleaned_data["password1"],
            password,
        )

        self.assertEqual(
            form.cleaned_data["password2"],
            password,
        )

    def test_oversized_password_is_rejected(self):

        data = self.valid_data()
        data["password1"] = "A" * 129

        self.assert_length_error(
            StudentRegistrationForm(data),
            "password1",
        )

    def test_oversized_password_confirmation_is_rejected(self):

        data = self.valid_data()
        data["password2"] = "A" * 129

        self.assert_length_error(
            StudentRegistrationForm(data),
            "password2",
        )
