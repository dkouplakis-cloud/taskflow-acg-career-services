"""
Independent security regression tests for centralized
role-based authorization.
"""

from unittest.mock import Mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.test import RequestFactory, TestCase

from core.models import UserProfile
from core.permissions import role_required


class RoleAuthorizationSecurityTests(TestCase):

    @classmethod
    def setUpTestData(cls):

        cls.administrator = (
            get_user_model().objects.create_user(
                username="security_test_administrator",
                password="AdminTestPassword!123",
            )
        )

        UserProfile.objects.filter(
            user=cls.administrator
        ).update(
            role=UserProfile.Role.ADMIN
        )

        cls.student = (
            get_user_model().objects.create_user(
                username="security_test_student",
                password="StudentTestPassword!123",
            )
        )

    def setUp(self):

        self.factory = RequestFactory()

        self.protected_view = Mock(
            return_value=HttpResponse(
                "Protected administrator content."
            )
        )

        self.authorized_view = role_required(
            UserProfile.Role.ADMIN
        )(self.protected_view)

    def make_request(self, user):

        request = self.factory.get(
            "/manage/security-test/"
        )

        request.user = user

        return request

    def assert_access_denied(self, user):

        request = self.make_request(user)

        with self.assertRaises(PermissionDenied):

            self.authorized_view(request)

        self.protected_view.assert_not_called()

    def test_anonymous_user_is_redirected(self):

        request = self.make_request(
            AnonymousUser()
        )

        response = self.authorized_view(request)

        self.assertEqual(
            response.status_code,
            302,
        )

        self.protected_view.assert_not_called()

    def test_active_administrator_is_authorized(self):

        request = self.make_request(
            self.administrator
        )

        response = self.authorized_view(request)

        self.assertEqual(
            response.status_code,
            200,
        )

        self.protected_view.assert_called_once_with(
            request
        )

    def test_regular_student_is_denied(self):

        self.assert_access_denied(
            self.student
        )

    def test_inactive_administrator_is_denied(self):

        # Simulate an inactive authenticated user object
        # without relying on authentication middleware.
        self.administrator.is_active = False

        self.assert_access_denied(
            self.administrator
        )

    def test_stale_active_user_object_is_denied(self):

        administrator = self.administrator

        self.assertTrue(
            administrator.is_active
        )

        # Deactivate the account directly in the database
        # while retaining the previously loaded user object.
        get_user_model().objects.filter(
            pk=administrator.pk
        ).update(
            is_active=False
        )

        # Confirm that the in-memory object is outdated.
        self.assertTrue(
            administrator.is_active
        )

        self.assertFalse(
            get_user_model().objects.get(
                pk=administrator.pk
            ).is_active
        )

        self.assert_access_denied(
            administrator
        )
