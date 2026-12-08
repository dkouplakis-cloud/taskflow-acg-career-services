"""Public information pages retain access controls and contact form security."""

from django.test import Client, TestCase
from django.urls import reverse

from core.models import ContactMessage


class PublicInformationPageTests(TestCase):
    def setUp(self):
        self.client = Client(enforce_csrf_checks=True)
        self.url = reverse("core:contact")
        self.payload = {
            "name": "Anonymous test visitor",
            "email": "visitor@example.com",
            "subject": "feedback",
            "message": "A test message for the public contact form.",
        }

    def csrf_token(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        return str(response.context["csrf_token"])

    def test_guest_about_uses_public_catalogue_destination(self):
        response = self.client.get(reverse("core:about"))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["can_access_workspace"])
        self.assertContains(response, (
            f'<a href="{reverse("catalog:list")}" '
            'class="primary-button">Explore TaskFlow</a>'
        ), html=True)
        self.assertNotContains(response, f'href="{reverse("projects:project_list")}"')

    def test_guest_contact_form_is_available(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="contact-form"')
        self.assertContains(response, 'name="csrfmiddlewaretoken"')
        self.assertNotContains(response, f'href="{reverse("projects:project_list")}"')

    def test_guest_valid_contact_submission_with_csrf(self):
        token = self.csrf_token()
        before = ContactMessage.objects.count()
        response = self.client.post(self.url, {**self.payload, "csrfmiddlewaretoken": token})
        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.json()["success"])
        self.assertEqual(ContactMessage.objects.count(), before + 1)
        self.assertTrue(ContactMessage.objects.filter(**self.payload).exists())

    def test_guest_invalid_contact_submission_is_not_saved(self):
        token = self.csrf_token()
        before = ContactMessage.objects.count()
        response = self.client.post(self.url, {
            **self.payload, "email": "not-an-email", "message": "short",
            "csrfmiddlewaretoken": token,
        })
        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.json()["success"])
        self.assertIn("email", response.json()["errors"])
        self.assertIn("message", response.json()["errors"])
        self.assertEqual(ContactMessage.objects.count(), before)

    def test_guest_contact_submission_requires_csrf(self):
        before = ContactMessage.objects.count()
        response = self.client.post(self.url, self.payload)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(ContactMessage.objects.count(), before)
