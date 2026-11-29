
"""
HTTP-level regression tests for TaskFlow personal accounts.

Verify authentication, session authorization, ownership,
CSRF protection, profile editing, avatar management,
personalized dashboards and navigation.
"""

from io import BytesIO
from tempfile import TemporaryDirectory

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db.models import F
from django.test import Client, TestCase
from django.urls import reverse

from PIL import Image

from catalog.cart import CART_SESSION_KEY
from catalog.models import (
    CatalogActivity,
    CatalogItem,
    CatalogRating,
    Category,
    Order,
)

from .models import UserProfile
from .session_security import SESSION_GENERATION_KEY


class PersonalAccountViewTests(TestCase):
    """
    Verify personal account functionality through
    Django's actual HTTP request and middleware lifecycle.
    """

    PASSWORD = "K8!vR4#mZ9@qL2$x"

    def setUp(self):
        User = get_user_model()

        self.user = User.objects.create_user(
            username="personal_student",
            password=self.PASSWORD,
            first_name="Alex",
            last_name="Student",
            email="personal@example.com",
        )

        self.other_user = User.objects.create_user(
            username="other_personal_student",
            first_name="Other",
            last_name="Student",
            email="other@example.com",
        )

        self.detail_url = reverse("profile:detail")
        self.edit_url = reverse("profile:edit")
        self.dashboard_url = reverse("profile:dashboard")

        self.valid_details = {
            "action": "details",
            "first_name": "Alexander",
            "last_name": "Student",
            "bio": "Interested in cybersecurity careers.",
        }

        self.category = Category.objects.create(
            name="Personal Dashboard Workshops",
            slug="personal-dashboard-workshops",
            is_active=True,
        )

        self.item = self.create_item(
            "Personal CV Workshop",
            "personal-cv-workshop",
        )

        self.other_item = self.create_item(
            "Other Account Exclusive Workshop",
            "other-account-exclusive-workshop",
        )

        self.client.force_login(self.user)

    def create_item(self, name, slug):
        """Create a visible catalogue service."""

        return CatalogItem.objects.create(
            name=name,
            slug=slug,
            category=self.category,
            description="Career development workshop.",
            image="catalog/items/test-image.png",
            is_active=True,
            is_available=True,
        )

    def get_profile(self):
        """Retrieve fresh profile data from the database."""

        return UserProfile.objects.get(
            user_id=self.user.pk
        )

    def make_avatar(self):
        """Generate a harmless valid image for upload."""

        with BytesIO() as output:

            image = Image.new(
                "RGB",
                (800, 600),
                "blue",
            )

            image.save(output, format="PNG")

            return SimpleUploadedFile(
                "profile-test.png",
                output.getvalue(),
                content_type="image/png",
            )

    def record_view(self, user, item):
        """Create a controlled browsing activity record."""

        return CatalogActivity.objects.create(
            user=user,
            item=item,
            activity_type=CatalogActivity.ActivityType.VIEW,
        )

    def test_anonymous_users_require_authentication(self):
        anonymous_client = Client()

        for url in (
            self.detail_url,
            self.edit_url,
            self.dashboard_url,
        ):
            with self.subTest(url=url):

                response = anonymous_client.get(url)

                self.assertRedirects(
                    response,
                    f"{reverse('login')}?next={url}",
                    fetch_redirect_response=False,
                )

    def test_all_application_roles_can_access_personal_pages(self):
        for role in (
            UserProfile.Role.REGULAR,
            UserProfile.Role.POWER,
            UserProfile.Role.ADMIN,
        ):
            with self.subTest(role=role):

                UserProfile.objects.filter(
                    user=self.user
                ).update(role=role)

                for url in (
                    self.detail_url,
                    self.edit_url,
                    self.dashboard_url,
                ):
                    response = self.client.get(url)

                    self.assertEqual(
                        response.status_code,
                        200,
                    )

    def test_unsupported_http_methods_are_rejected(self):
        for url in (
            self.detail_url,
            self.dashboard_url,
        ):
            with self.subTest(url=url):

                self.assertEqual(
                    self.client.post(url).status_code,
                    405,
                )

        self.assertEqual(
            self.client.put(self.edit_url).status_code,
            405,
        )

        self.assertEqual(
            self.client.delete(self.edit_url).status_code,
            405,
        )

    def test_personal_pages_prevent_response_caching(self):
        for url in (
            self.detail_url,
            self.edit_url,
            self.dashboard_url,
        ):
            with self.subTest(url=url):

                response = self.client.get(url)

                self.assertEqual(response.status_code, 200)

                cache_control = response.headers.get(
                    "Cache-Control",
                    "",
                )

                self.assertIn("no-store", cache_control)
                self.assertIn("private", cache_control)

    def test_profile_identity_cannot_be_overridden_by_query(self):
        response = self.client.get(
            self.detail_url,
            {
                "user_id": self.other_user.pk,
                "username": self.other_user.username,
            },
        )

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            response.context["account"].pk,
            self.user.pk,
        )

        self.assertContains(response, self.user.email)

        self.assertNotContains(
            response,
            self.other_user.email,
        )

    def test_profile_edit_updates_only_authorized_fields(self):
        original_generation = (
            self.get_profile().session_generation
        )

        data = {
            **self.valid_details,
            "user_id": self.other_user.pk,
            "username": "forged_username",
            "email": "forged@example.com",
            "role": UserProfile.Role.ADMIN,
            "is_staff": True,
            "is_superuser": True,
            "is_active": False,
            "session_generation": 999,
        }

        response = self.client.post(
            self.edit_url,
            data,
        )

        self.assertRedirects(
            response,
            self.edit_url,
            fetch_redirect_response=False,
        )

        self.user.refresh_from_db()
        self.other_user.refresh_from_db()

        profile = self.get_profile()

        self.assertEqual(
            self.user.first_name,
            "Alexander",
        )

        self.assertEqual(
            profile.bio,
            self.valid_details["bio"],
        )

        self.assertEqual(
            self.user.username,
            "personal_student",
        )

        self.assertEqual(
            self.user.email,
            "personal@example.com",
        )

        self.assertEqual(
            profile.role,
            UserProfile.Role.REGULAR,
        )

        self.assertEqual(
            profile.session_generation,
            original_generation,
        )

        self.assertTrue(self.user.is_active)
        self.assertFalse(self.user.is_staff)
        self.assertFalse(self.user.is_superuser)

        self.assertEqual(
            self.other_user.first_name,
            "Other",
        )

        self.assertEqual(
            self.other_user.profile.bio,
            "",
        )

        # Confirm the updated information is rendered.
        response = self.client.get(self.detail_url)

        self.assertContains(
            response,
            "Alexander Student",
        )

        self.assertContains(
            response,
            self.valid_details["bio"],
        )

    def test_invalid_personal_information_is_not_saved(self):
        data = {
            **self.valid_details,
            "first_name": "",
        }

        response = self.client.post(
            self.edit_url,
            data,
        )

        self.assertEqual(response.status_code, 200)

        self.assertIn(
            "first_name",
            response.context["details_form"].errors,
        )

        self.user.refresh_from_db()

        self.assertEqual(self.user.first_name, "Alex")
        self.assertEqual(self.get_profile().bio, "")

    def test_unsupported_profile_operation_is_rejected(self):
        response = self.client.post(
            self.edit_url,
            {"action": "change_role"},
        )

        self.assertEqual(response.status_code, 400)

        self.assertEqual(
            self.get_profile().role,
            UserProfile.Role.REGULAR,
        )

    def test_profile_modifications_require_csrf_protection(self):
        csrf_client = Client(
            enforce_csrf_checks=True
        )

        csrf_client.force_login(self.user)

        for data in (
            self.valid_details,
            {"action": "upload_avatar"},
            {"action": "remove_avatar"},
        ):
            with self.subTest(action=data["action"]):

                response = csrf_client.post(
                    self.edit_url,
                    data,
                )

                self.assertEqual(
                    response.status_code,
                    403,
                )

        self.user.refresh_from_db()

        self.assertEqual(self.user.first_name, "Alex")
        self.assertEqual(self.get_profile().bio, "")
        self.assertFalse(self.get_profile().avatar)

    def test_avatar_upload_and_removal_through_http(self):
        # Isolate all uploaded test files from real media.
        with TemporaryDirectory() as media_root:

            with self.settings(MEDIA_ROOT=media_root):

                response = self.client.post(
                    self.edit_url,
                    {
                        "action": "upload_avatar",
                        "avatar": self.make_avatar(),
                    },
                )

                self.assertRedirects(
                    response,
                    self.edit_url,
                    fetch_redirect_response=False,
                )

                avatar = self.get_profile().avatar

                self.assertTrue(avatar)

                filename = avatar.name
                storage = avatar.storage

                self.assertTrue(
                    storage.exists(filename)
                )

                response = self.client.get(
                    self.detail_url
                )

                self.assertContains(
                    response,
                    avatar.url,
                )

                # Execute deferred cleanup callbacks
                # within Django's TestCase environment.
                with self.captureOnCommitCallbacks(
                    execute=True
                ):

                    response = self.client.post(
                        self.edit_url,
                        {"action": "remove_avatar"},
                    )

                    self.assertRedirects(
                        response,
                        self.edit_url,
                        fetch_redirect_response=False,
                    )

                self.assertFalse(
                    self.get_profile().avatar
                )

                self.assertFalse(
                    storage.exists(filename)
                )

    def test_invalid_avatar_upload_is_rejected(self):
        invalid_image = SimpleUploadedFile(
            "invalid.png",
            b"This is not a valid image.",
            content_type="image/png",
        )

        with TemporaryDirectory() as media_root:

            with self.settings(MEDIA_ROOT=media_root):

                response = self.client.post(
                    self.edit_url,
                    {
                        "action": "upload_avatar",
                        "avatar": invalid_image,
                    },
                )

                self.assertEqual(
                    response.status_code,
                    200,
                )

                self.assertIn(
                    "avatar",
                    response.context["avatar_form"].errors,
                )

                self.assertFalse(
                    self.get_profile().avatar
                )

    def test_dashboard_excludes_other_accounts_activity(self):
        self.record_view(
            self.user,
            self.item,
        )

        self.record_view(
            self.other_user,
            self.other_item,
        )

        own_order = Order.objects.create(
            user=self.user
        )

        other_order = Order.objects.create(
            user=self.other_user
        )

        CatalogRating.objects.create(
            user=self.user,
            item=self.item,
            score=4,
        )

        CatalogRating.objects.create(
            user=self.other_user,
            item=self.other_item,
            score=5,
        )

        session = self.client.session

        session[CART_SESSION_KEY] = {
            str(self.item.pk): 2,
        }

        session.save()

        # Forged account selectors must be ignored.
        response = self.client.get(
            self.dashboard_url,
            {"user_id": self.other_user.pk},
        )

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            response.context["account"].pk,
            self.user.pk,
        )

        self.assertEqual(
            response.context["total_viewed_services"],
            1,
        )

        self.assertEqual(
            response.context["total_orders"],
            1,
        )

        self.assertEqual(
            response.context["total_ratings"],
            1,
        )

        self.assertEqual(
            response.context["cart_quantity"],
            2,
        )

        # Personal browsing history must contain only
        # services viewed by the authenticated account.
        self.assertEqual(
            [
                item.pk
                for item in response.context["recently_viewed"]
            ],
            [self.item.pk],
        )

        # Personal ratings must belong exclusively
        # to the authenticated account.
        self.assertEqual(
            [
                (rating.user_id, rating.item_id, rating.score)
                for rating in response.context["recent_ratings"]
            ],
            [(self.user.pk, self.item.pk, 4)],
        )

        # Historical orders must remain account-specific.
        self.assertEqual(
            [
                order.pk
                for order in response.context["recent_orders"]
            ],
            [own_order.pk],
        )

        # Verify that rendered personal activity sections
        # do not expose another account's activity.
        html = response.content.decode(response.charset)

        recently_viewed_section = (
            html.split('id="recently-viewed"', 1)[1]
            .split("</section>", 1)[0]
        )

        recent_ratings_section = (
            html.split('id="recent-ratings"', 1)[1]
            .split("</section>", 1)[0]
        )

        self.assertIn(
            self.item.name,
            recently_viewed_section,
        )

        self.assertIn(
            self.item.name,
            recent_ratings_section,
        )

        self.assertNotIn(
            self.other_item.name,
            recently_viewed_section,
        )

        self.assertNotIn(
            self.other_item.name,
            recent_ratings_section,
        )

        # Publicly available services may appear as
        # recommendations regardless of who viewed them.
        recommendations = response.context["recommendations"]

        self.assertIn(
            self.other_item.pk,
            [
                recommendation["item"].pk
                for recommendation in recommendations
            ],
        )

        self.assertContains(
            response,
            "Recommended for You",
        )

        self.assertContains(
            response,
            self.other_item.name,
        )

        self.assertContains(
            response,
            reverse(
                "catalog:order_confirmation",
                args=[own_order.pk],
            ),
        )

        self.assertNotContains(
            response,
            reverse(
                "catalog:order_confirmation",
                args=[other_order.pk],
            ),
        )

    def test_catalogue_visits_populate_the_dashboard(self):
        detail_url = reverse(
            "catalog:detail",
            kwargs={"slug": self.item.slug},
        )

        # Visit the actual catalogue endpoint twice.
        for _ in range(2):

            response = self.client.get(detail_url)

            self.assertEqual(
                response.status_code,
                200,
            )

        response = self.client.get(
            self.dashboard_url
        )

        self.assertEqual(response.status_code, 200)

        # Two activity events, one distinct service.
        self.assertEqual(
            CatalogActivity.objects.filter(
                user=self.user,
                item=self.item,
            ).count(),
            2,
        )

        self.assertEqual(
            response.context["total_viewed_services"],
            1,
        )

        self.assertEqual(
            len(response.context["recently_viewed"]),
            1,
        )

        self.assertContains(response, self.item.name)

    def test_account_navigation_preserves_role_restrictions(self):
        response = self.client.get(
            self.dashboard_url
        )

        self.assertContains(
            response,
            f'href="{self.detail_url}"',
        )

        self.assertContains(
            response,
            f'href="{self.dashboard_url}"',
        )

        admin_url = reverse(
            "catalog_management:dashboard"
        )

        self.assertNotContains(
            response,
            f'href="{admin_url}"',
        )

        UserProfile.objects.filter(
            user=self.user
        ).update(role=UserProfile.Role.ADMIN)

        response = self.client.get(
            self.dashboard_url
        )

        self.assertContains(
            response,
            f'href="{admin_url}"',
        )

    def test_login_preserves_safe_redirect_handling(self):
        self.client.logout()

        catalogue_url = reverse("catalog:list")

        # A valid local destination takes precedence.
        response = self.client.post(
            reverse("login"),
            {
                "username": self.user.username,
                "password": self.PASSWORD,
                "next": catalogue_url,
            },
        )

        self.assertRedirects(
            response,
            catalogue_url,
            fetch_redirect_response=False,
        )

        self.client.logout()

        # An external redirect must not be accepted.
        response = self.client.post(
            reverse("login"),
            {
                "username": self.user.username,
                "password": self.PASSWORD,
                "next": "https://example.com/",
            },
        )

        self.assertRedirects(
            response,
            self.dashboard_url,
            fetch_redirect_response=False,
        )

    def test_obsolete_session_cannot_access_personal_pages(self):
        # Simulate revocation after successful authentication.
        UserProfile.objects.filter(
            user=self.user
        ).update(
            session_generation=F(
                "session_generation"
            ) + 1
        )

        for url in (
            self.detail_url,
            self.edit_url,
            self.dashboard_url,
        ):
            with self.subTest(url=url):

                response = self.client.get(url)

                self.assertRedirects(
                    response,
                    f"{reverse('login')}?next={url}",
                    fetch_redirect_response=False,
                )

        self.assertNotIn(
            "_auth_user_id",
            self.client.session,
        )

        self.assertNotIn(
            SESSION_GENERATION_KEY,
            self.client.session,
        )