"""Regression coverage for branded account and administration navigation."""

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import UserProfile


class AccountNavigationCompletenessTests(TestCase):
    PASSWORD = "K8!vR4#mZ9@qL2$x"
    NEW_PASSWORD = "W7!bJ3#pN8@rT5$v"
    ADMIN_TOOLS = (
        "catalog_management:dashboard",
        "catalog_management:item_list",
        "catalog_management:category_list",
        "user_management:user_list",
        "registration_management:request_list",
        "catalog_management:order_list",
        "catalog_management:analytics",
    )

    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.administrator = User.objects.create_superuser(
            username="gateway_admin", password=cls.PASSWORD,
            email="gateway-admin@example.com",
        )
        cls.administrator.profile.role = UserProfile.Role.ADMIN
        cls.administrator.profile.save(update_fields=["role"])
        cls.staff = User.objects.create_user(
            username="gateway_staff", password=cls.PASSWORD,
            is_staff=True,
        )
        cls.student = User.objects.create_user(
            username="gateway_student", password=cls.PASSWORD,
        )

    def test_login_links_to_available_registration(self):
        response = self.client.get(reverse("login"))
        self.assertContains(response, "Request a student account")
        self.assertContains(response, reverse("student_register"))
        self.assertNotContains(response, "Account registration will be available soon")

    def test_admin_gateway_links_to_protected_tools(self):
        self.client.force_login(self.administrator)
        response = self.client.get(reverse("admin:index"))
        self.assertTemplateUsed(response, "admin/taskflow_index.html")
        self.assertContains(response, "Administration Gateway")
        for name in self.ADMIN_TOOLS:
            with self.subTest(name=name):
                self.assertContains(response, f'href="{reverse(name)}"')
        self.assertEqual(list(admin.site._registry), [])

    def test_native_staff_without_app_role_cannot_use_admin_tools(self):
        self.client.force_login(self.staff)
        response = self.client.get(reverse("admin:index"))
        self.assertContains(response, "does not have TaskFlow administration privileges")
        for name in self.ADMIN_TOOLS:
            with self.subTest(name=name):
                url = reverse(name)
                self.assertNotContains(response, f'href="{url}"')
                self.assertEqual(self.client.get(url).status_code, 403)

    def test_regular_student_cannot_enter_native_admin(self):
        self.client.force_login(self.student)
        response = self.client.get(reverse("admin:index"))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.startswith(reverse("admin:login")))

    def test_password_change_uses_branded_form(self):
        self.client.force_login(self.student)
        response = self.client.get(reverse("password_change"))
        self.assertTemplateUsed(response, "registration/password_change_form.html")
        for field in ("old_password", "new_password1", "new_password2"):
            self.assertContains(response, f'name="{field}"')
        self.assertContains(response, 'name="csrfmiddlewaretoken"')
        self.assertContains(response, reverse("profile:detail"))

    def test_invalid_password_change_preserves_password(self):
        self.client.force_login(self.student)
        response = self.client.post(reverse("password_change"), {
            "old_password": "incorrect-password",
            "new_password1": self.NEW_PASSWORD,
            "new_password2": self.NEW_PASSWORD,
        })
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].errors)
        self.student.refresh_from_db()
        self.assertTrue(self.student.check_password(self.PASSWORD))

    def test_password_change_success_uses_branded_confirmation(self):
        self.client.force_login(self.student)
        response = self.client.post(reverse("password_change"), {
            "old_password": self.PASSWORD,
            "new_password1": self.NEW_PASSWORD,
            "new_password2": self.NEW_PASSWORD,
        }, follow=True)
        self.assertTemplateUsed(response, "registration/password_change_done.html")
        self.assertContains(response, "Your password has been updated successfully.")
        self.student.refresh_from_db()
        self.assertTrue(self.student.check_password(self.NEW_PASSWORD))
        self.assertEqual(self.client.get(reverse("profile:detail")).status_code, 200)

    def test_anonymous_password_change_requires_login(self):
        response = self.client.get(reverse("password_change"))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.startswith(reverse("login")))
