
"""
Security regression tests for Django's built-in administration.

Ensure that alternative account and group management
endpoints cannot bypass TaskFlow's protected services.
"""

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse

from .models import UserProfile


class BuiltInAdminSecurityTests(TestCase):
    """
    Verify that TaskFlow remains the authoritative
    web interface for account and group management.
    """

    @classmethod
    def setUpTestData(cls):
        """Create isolated administrative test fixtures."""

        User = get_user_model()

        cls.administrator = User.objects.create_superuser(
            username="admin_security_test",
            email="admin.security@example.com",
            password="AdminSecurity!123",
        )

        cls.administrator.profile.role = (
            UserProfile.Role.ADMIN
        )

        cls.administrator.profile.save(
            update_fields=["role"]
        )

        cls.target = User.objects.create_user(
            username="admin_security_target",
            email="admin.target@example.com",
        )

        cls.group = Group.objects.create(
            name="Admin Security Test Group"
        )

    def setUp(self):
        """Authenticate an authorized Django superuser."""

        self.client.force_login(
            self.administrator
        )

        self.admin_url = reverse("admin:index")

    def test_account_and_group_models_are_unregistered(self):
        """
        Neither model may expose an alternative
        management interface through Django admin.
        """

        self.assertFalse(
            admin.site.is_registered(
                get_user_model()
            )
        )

        self.assertFalse(
            admin.site.is_registered(Group)
        )

    def test_builtin_user_management_endpoints_are_removed(self):
        """
        Direct URL access must not bypass TaskFlow's
        account management and lifecycle services.
        """

        user_id = self.target.pk

        endpoints = (
            "auth/user/",
            "auth/user/add/",
            f"auth/user/{user_id}/change/",
            f"auth/user/{user_id}/delete/",
            f"auth/user/{user_id}/password/",
        )

        for endpoint in endpoints:

            with self.subTest(endpoint=endpoint):

                url = self.admin_url + endpoint

                # Even a Django superuser must not
                # access the removed management views.
                self.assertEqual(
                    self.client.get(url).status_code,
                    404,
                )

                self.assertEqual(
                    self.client.post(url, {}).status_code,
                    404,
                )

        # The target account must remain unaffected.
        self.target.refresh_from_db()

        self.assertTrue(
            self.target.is_active
        )

    def test_builtin_group_management_endpoints_are_removed(self):
        """
        Groups used by workspace authorization must
        not be modifiable through Django administration.
        """

        group_id = self.group.pk

        endpoints = (
            "auth/group/",
            "auth/group/add/",
            f"auth/group/{group_id}/change/",
            f"auth/group/{group_id}/delete/",
        )

        for endpoint in endpoints:

            with self.subTest(endpoint=endpoint):

                url = self.admin_url + endpoint

                self.assertEqual(
                    self.client.get(url).status_code,
                    404,
                )

                self.assertEqual(
                    self.client.post(url, {}).status_code,
                    404,
                )

        # The existing group must remain unaffected.
        self.group.refresh_from_db()

        self.assertEqual(
            self.group.name,
            "Admin Security Test Group",
        )

    def test_custom_administration_remains_available(self):
        """
        Removing alternative management endpoints
        must not disable legitimate administration.
        """

        urls = (
            reverse("admin:index"),
            reverse("catalog_management:dashboard"),
            reverse("user_management:user_list"),
            reverse("registration_management:request_list"),
        )

        for url in urls:

            with self.subTest(url=url):

                response = self.client.get(url)

                self.assertEqual(
                    response.status_code,
                    200,
                )