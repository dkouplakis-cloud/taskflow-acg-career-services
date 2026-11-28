
"""
Regression tests for transactional self-service profiles.

Verify authenticated ownership, restricted field updates,
session authorization and atomic database persistence.
"""

from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import (
    PermissionDenied,
    ValidationError,
)
from django.db import IntegrityError
from django.db.models import F
from django.test import TestCase

from .models import UserProfile
from .profile_forms import ProfileDetailsForm
from .profile_services import update_profile_details
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from PIL import Image

from .profile_forms import AvatarUploadForm
from .profile_services import (
    update_profile_avatar,
    remove_profile_avatar,
)


class ProfileDetailsServiceTests(TestCase):
    """
    Verify secure persistence of personal profile details.
    """

    def setUp(self):
        User = get_user_model()

        self.user = User.objects.create_user(
            username="profile_student",
            first_name="Alex",
            last_name="Student",
            email="student@example.com",
        )

        self.other_user = User.objects.create_user(
            username="other_student",
            first_name="Other",
            last_name="Student",
            email="other@example.com",
        )

        self.generation = (
            self.user.profile.session_generation
        )

        self.valid_data = {
            "first_name": "Alexander",
            "last_name": "Student Updated",
            "bio": "Interested in cybersecurity careers.",
        }

    def update_profile(self, **overrides):
        """Submit a valid profile update by default."""

        arguments = {
            "actor": self.user,
            "session_generation": self.generation,
            "form": ProfileDetailsForm(
                data=self.valid_data
            ),
        }

        arguments.update(overrides)

        return update_profile_details(**arguments)

    def assert_original_details_preserved(self):
        """Confirm unsuccessful operations changed nothing."""

        self.user.refresh_from_db()

        self.assertEqual(
            self.user.first_name,
            "Alex"
        )

        self.assertEqual(
            self.user.last_name,
            "Student"
        )

        self.assertEqual(
            self.user.profile.bio,
            ""
        )

    def test_authenticated_user_can_update_profile(self):
        account = self.update_profile()

        self.user.refresh_from_db()

        self.assertEqual(account.pk, self.user.pk)

        self.assertEqual(
            self.user.first_name,
            self.valid_data["first_name"]
        )

        self.assertEqual(
            self.user.last_name,
            self.valid_data["last_name"]
        )

        self.assertEqual(
            self.user.profile.bio,
            self.valid_data["bio"]
        )

    def test_forged_account_fields_are_ignored(self):
        data = {
            **self.valid_data,
            "user_id": self.other_user.pk,
            "username": "administrator",
            "email": "changed@example.com",
            "role": UserProfile.Role.ADMIN,
            "is_superuser": True,
            "is_staff": True,
            "is_active": False,
            "session_generation": 999,
        }

        original_password = self.user.password

        self.update_profile(
            form=ProfileDetailsForm(data=data)
        )

        self.user.refresh_from_db()
        self.other_user.refresh_from_db()

        self.assertEqual(
            self.user.first_name,
            self.valid_data["first_name"]
        )

        self.assertEqual(
            self.user.username,
            "profile_student"
        )

        self.assertEqual(
            self.user.email,
            "student@example.com"
        )

        self.assertEqual(
            self.user.password,
            original_password
        )

        self.assertEqual(
            self.user.profile.role,
            UserProfile.Role.REGULAR
        )

        self.assertFalse(self.user.is_staff)
        self.assertFalse(self.user.is_superuser)
        self.assertTrue(self.user.is_active)

        self.assertEqual(
            self.user.profile.session_generation,
            self.generation
        )

        # Another account must remain unaffected.
        self.assertEqual(
            self.other_user.first_name,
            "Other"
        )

        self.assertEqual(
            self.other_user.profile.bio,
            ""
        )

    def test_anonymous_actor_is_rejected(self):
        with self.assertRaises(PermissionDenied):
            self.update_profile(
                actor=AnonymousUser()
            )

        self.assert_original_details_preserved()

    def test_inactive_account_is_rejected(self):
        User = get_user_model()

        # Simulate deactivation after authentication.
        User.objects.filter(
            pk=self.user.pk
        ).update(is_active=False)

        with self.assertRaises(PermissionDenied):
            self.update_profile()

        self.assert_original_details_preserved()

    def test_obsolete_session_generation_is_rejected(self):
        UserProfile.objects.filter(
            user=self.user
        ).update(
            session_generation=F(
                "session_generation"
            ) + 1
        )

        with self.assertRaises(PermissionDenied):
            self.update_profile()

        self.assert_original_details_preserved()

    def test_invalid_session_generations_are_rejected(self):
        for generation in (
            None,
            True,
            False,
            "1",
            0,
            -1,
            1.0,
        ):
            with self.subTest(generation=generation):

                with self.assertRaises(PermissionDenied):
                    self.update_profile(
                        session_generation=generation
                    )

        self.assert_original_details_preserved()

    def test_missing_profile_is_rejected(self):
        self.user.profile.delete()

        with self.assertRaises(PermissionDenied):
            self.update_profile()

        self.user.refresh_from_db()

        self.assertEqual(
            self.user.first_name,
            "Alex"
        )

        self.assertFalse(
            UserProfile.objects.filter(
                user=self.user
            ).exists()
        )

    def test_invalid_profile_information_is_rejected(self):
        data = {
            **self.valid_data,
            "first_name": "",
        }

        with self.assertRaises(ValidationError):
            self.update_profile(
                form=ProfileDetailsForm(data=data)
            )

        self.assert_original_details_preserved()

    def test_profile_save_failure_rolls_back_user_changes(self):
        # Simulate failure after the User update has occurred.
        with patch.object(
            UserProfile,
            "save",
            side_effect=IntegrityError(
                "Simulated profile persistence failure."
            )
        ):

            with self.assertRaises(IntegrityError):
                self.update_profile()

        # Neither model may retain a partial update.
        self.assert_original_details_preserved()

class AvatarStorageServiceTests(TestCase):
    """
    Verify safe avatar storage, replacement, removal
    and cleanup using isolated temporary media storage.
    """

    def setUp(self):
        # Never write test images into production media.
        self.media_directory = TemporaryDirectory()
        self.addCleanup(self.media_directory.cleanup)

        self.media_settings = override_settings(
            MEDIA_ROOT=self.media_directory.name
        )

        self.media_settings.enable()
        self.addCleanup(self.media_settings.disable)

        User = get_user_model()

        self.user = User.objects.create_user(
            username="avatar_student"
        )

        self.other_user = User.objects.create_user(
            username="other_avatar_student"
        )

        self.generation = (
            self.user.profile.session_generation
        )

    def make_avatar_form(self, color="blue"):
        """Create a valid normalized avatar upload."""

        with BytesIO() as output:
            image = Image.new(
                "RGB",
                (800, 600),
                color,
            )

            image.save(output, format="PNG")

            upload = SimpleUploadedFile(
                "avatar.png",
                output.getvalue(),
                content_type="image/png",
            )

        return AvatarUploadForm(
            files={"avatar": upload}
        )

    def upload_avatar(self, color="blue", **overrides):
        """Upload an avatar for the test account."""

        arguments = {
            "actor": self.user,
            "session_generation": self.generation,
            "form": self.make_avatar_form(color),
        }

        arguments.update(overrides)

        return update_profile_avatar(**arguments)

    def remove_avatar(self, **overrides):
        """Remove the test account's current avatar."""

        arguments = {
            "actor": self.user,
            "session_generation": self.generation,
        }

        arguments.update(overrides)

        return remove_profile_avatar(**arguments)

    def current_avatar(self):
        """Retrieve the avatar from fresh database state."""

        self.user.refresh_from_db()

        return self.user.profile.avatar

    def stored_files(self):
        """List files written into isolated media storage."""

        return sorted(
            path
            for path in Path(
                self.media_directory.name
            ).rglob("*")
            if path.is_file()
        )

    def test_avatar_is_saved_as_normalized_png(self):
        self.upload_avatar()

        avatar = self.current_avatar()

        self.assertRegex(
            avatar.name,
            r"^profiles/avatars/[0-9a-f]{32}\.png$"
        )

        self.assertTrue(
            avatar.storage.exists(avatar.name)
        )

        with Image.open(avatar.path) as image:
            self.assertEqual(image.format, "PNG")
            self.assertEqual(image.size, (512, 384))

        self.assertEqual(len(self.stored_files()), 1)

    def test_replacement_deletes_previous_file_after_commit(self):
        self.upload_avatar()

        old_avatar = self.current_avatar()
        old_filename = old_avatar.name
        storage = old_avatar.storage

        # TestCase normally rolls back its outer transaction.
        # Execute registered callbacks explicitly for testing.
        with self.captureOnCommitCallbacks(execute=True):

            self.upload_avatar(color="red")

            new_filename = self.current_avatar().name

            self.assertNotEqual(
                old_filename,
                new_filename
            )

            # The previous image must still exist before
            # post-commit cleanup executes.
            self.assertTrue(
                storage.exists(old_filename)
            )

        self.assertFalse(
            storage.exists(old_filename)
        )

        self.assertTrue(
            storage.exists(new_filename)
        )

        self.assertEqual(len(self.stored_files()), 1)

    def test_avatar_removal_clears_reference_and_file(self):
        self.upload_avatar()

        avatar = self.current_avatar()
        filename = avatar.name
        storage = avatar.storage

        with self.captureOnCommitCallbacks(execute=True):
            self.remove_avatar()

            self.assertFalse(self.current_avatar())
            self.assertTrue(storage.exists(filename))

        self.assertFalse(storage.exists(filename))
        self.assertEqual(self.stored_files(), [])

    def test_removing_absent_avatar_is_harmless(self):
        self.remove_avatar()

        self.assertFalse(self.current_avatar())
        self.assertEqual(self.stored_files(), [])

    def test_database_failure_preserves_previous_avatar(self):
        self.upload_avatar()

        old_filename = self.current_avatar().name

        with patch.object(
            UserProfile,
            "save",
            side_effect=IntegrityError(
                "Simulated avatar persistence failure."
            )
        ):
            with self.assertRaises(IntegrityError):
                self.upload_avatar(color="red")

        avatar = self.current_avatar()

        self.assertEqual(avatar.name, old_filename)

        self.assertTrue(
            avatar.storage.exists(old_filename)
        )

        # The unsuccessful replacement must be removed.
        self.assertEqual(len(self.stored_files()), 1)

    def test_shared_avatar_reference_prevents_file_deletion(self):
        self.upload_avatar()

        avatar = self.current_avatar()
        filename = avatar.name
        storage = avatar.storage

        # Simulate an existing shared media reference.
        UserProfile.objects.filter(
            user=self.other_user
        ).update(avatar=filename)

        with self.captureOnCommitCallbacks(execute=True):
            self.remove_avatar()

        self.other_user.refresh_from_db()

        self.assertFalse(self.current_avatar())

        self.assertEqual(
            self.other_user.profile.avatar.name,
            filename
        )

        self.assertTrue(storage.exists(filename))

    def test_obsolete_session_cannot_upload_or_remove_avatar(self):
        self.upload_avatar()

        old_filename = self.current_avatar().name

        UserProfile.objects.filter(
            user=self.user
        ).update(
            session_generation=F(
                "session_generation"
            ) + 1
        )

        with self.assertRaises(PermissionDenied):
            self.upload_avatar(color="red")

        with self.assertRaises(PermissionDenied):
            self.remove_avatar()

        self.assertEqual(
            self.current_avatar().name,
            old_filename
        )

        self.assertEqual(len(self.stored_files()), 1)

    def test_inactive_account_cannot_upload_avatar(self):
        User = get_user_model()

        User.objects.filter(
            pk=self.user.pk
        ).update(is_active=False)

        with self.assertRaises(PermissionDenied):
            self.upload_avatar()

        self.assertFalse(self.current_avatar())
        self.assertEqual(self.stored_files(), [])

    def test_invalid_upload_creates_no_stored_file(self):
        upload = SimpleUploadedFile(
            "invalid.png",
            b"Invalid image content",
            content_type="image/png",
        )

        form = AvatarUploadForm(
            files={"avatar": upload}
        )

        with self.assertRaises(ValidationError):
            self.upload_avatar(form=form)

        self.assertFalse(self.current_avatar())
        self.assertEqual(self.stored_files(), [])