
"""
Regression tests for self-service profile validation.

Ensure that personal information is validated without
exposing security-sensitive account attributes.
"""

from io import BytesIO

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase

from PIL import Image
from PIL.PngImagePlugin import PngInfo

from .profile_forms import (
    ProfileDetailsForm,
    AvatarUploadForm,
)


class ProfileDetailsFormTests(SimpleTestCase):
    """
    Verify profile validation independently of persistence.
    """

    def setUp(self):
        self.valid_data = {
            "first_name": "Alex",
            "last_name": "Student",
            "bio": "Interested in career development.",
        }

    def test_valid_profile_information(self):
        form = ProfileDetailsForm(data=self.valid_data)

        self.assertTrue(form.is_valid(), form.errors)

    def test_names_and_biography_are_trimmed(self):
        data = {
            "first_name": "  Alex  ",
            "last_name": "  Student  ",
            "bio": "  Career interests  ",
        }

        form = ProfileDetailsForm(data=data)

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["first_name"], "Alex")
        self.assertEqual(form.cleaned_data["last_name"], "Student")
        self.assertEqual(form.cleaned_data["bio"], "Career interests")

    def test_names_are_required(self):
        for field in ("first_name", "last_name"):
            with self.subTest(field=field):
                data = self.valid_data.copy()
                data[field] = "   "

                form = ProfileDetailsForm(data=data)

                self.assertFalse(form.is_valid())
                self.assertIn(field, form.errors)

    def test_biography_is_optional(self):
        data = self.valid_data.copy()
        data["bio"] = ""

        form = ProfileDetailsForm(data=data)

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["bio"], "")

    def test_maximum_field_lengths_are_accepted(self):
        data = {
            "first_name": "A" * 150,
            "last_name": "B" * 150,
            "bio": "C" * 1000,
        }

        form = ProfileDetailsForm(data=data)

        self.assertTrue(form.is_valid(), form.errors)

    def test_excessive_field_lengths_are_rejected(self):
        limits = {
            "first_name": 150,
            "last_name": 150,
            "bio": 1000,
        }

        for field, limit in limits.items():
            with self.subTest(field=field):
                data = self.valid_data.copy()
                data[field] = "A" * (limit + 1)

                form = ProfileDetailsForm(data=data)

                self.assertFalse(form.is_valid())
                self.assertIn(field, form.errors)

    def test_international_names_are_supported(self):
        data = self.valid_data.copy()
        data["first_name"] = "Αλέξανδρος"
        data["last_name"] = "Παπαδόπουλος"

        form = ProfileDetailsForm(data=data)

        self.assertTrue(form.is_valid(), form.errors)

    def test_security_sensitive_fields_are_not_accepted(self):
        data = {
            **self.valid_data,
            "user": "999",
            "username": "administrator",
            "email": "other@example.com",
            "role": "admin",
            "is_staff": "true",
            "is_superuser": "true",
            "is_active": "true",
            "groups": "1",
            "session_generation": "999",
        }

        form = ProfileDetailsForm(data=data)

        self.assertTrue(form.is_valid(), form.errors)

        # Only explicitly declared fields may be cleaned.
        self.assertEqual(
            set(form.cleaned_data),
            {"first_name", "last_name", "bio"},
        )

    def test_extremely_long_biography_is_rejected(self):
        data = self.valid_data.copy()
        data["bio"] = "word " * 20000

        form = ProfileDetailsForm(data=data)

        self.assertFalse(form.is_valid())
        self.assertIn("bio", form.errors)

class AvatarUploadFormTests(SimpleTestCase):
    """
    Verify profile picture validation and normalization
    without writing files to application media storage.
    """

    def make_upload(
        self,
        *,
        image_format="PNG",
        size=(800, 600),
        mode="RGB",
        filename="profile.png",
        **save_options
    ):
        """Generate a real image for upload testing."""

        color = (
            (60, 100, 150, 128)
            if mode == "RGBA"
            else (60, 100, 150)
        )

        with BytesIO() as output:
            image = Image.new(mode, size, color)

            image.save(
                output,
                format=image_format,
                **save_options
            )

            return SimpleUploadedFile(
                filename,
                output.getvalue(),
                content_type=f"image/{image_format.lower()}",
            )

    def test_supported_formats_are_accepted(self):
        formats = (
            ("JPEG", "profile.jpg"),
            ("PNG", "profile.png"),
            ("WEBP", "profile.webp"),
        )

        for image_format, filename in formats:
            with self.subTest(format=image_format):
                upload = self.make_upload(
                    image_format=image_format,
                    filename=filename
                )

                form = AvatarUploadForm(
                    files={"avatar": upload}
                )

                self.assertTrue(
                    form.is_valid(),
                    form.errors
                )

                result = form.cleaned_data["avatar"]

                # Every accepted upload is converted to PNG.
                with Image.open(result) as image:
                    self.assertEqual(image.format, "PNG")

    def test_profile_picture_is_required(self):
        form = AvatarUploadForm(data={}, files={})

        self.assertFalse(form.is_valid())
        self.assertIn("avatar", form.errors)

    def test_invalid_image_content_is_rejected(self):
        upload = SimpleUploadedFile(
            "profile.png",
            b"This is not an image.",
            content_type="image/png",
        )

        form = AvatarUploadForm(
            files={"avatar": upload}
        )

        self.assertFalse(form.is_valid())
        self.assertIn("avatar", form.errors)

    def test_disallowed_filename_extension_is_rejected(self):
        upload = self.make_upload(
            filename="profile.exe"
        )

        form = AvatarUploadForm(
            files={"avatar": upload}
        )

        self.assertFalse(form.is_valid())
        self.assertIn("avatar", form.errors)

    def test_disallowed_actual_image_format_is_rejected(self):
        # A GIF renamed to PNG must still be rejected.
        upload = self.make_upload(
            image_format="GIF",
            filename="profile.png"
        )

        form = AvatarUploadForm(
            files={"avatar": upload}
        )

        self.assertFalse(form.is_valid())
        self.assertIn("avatar", form.errors)

    def test_oversized_upload_is_rejected(self):
        upload = SimpleUploadedFile(
            "profile.png",
            b"x" * (5 * 1024 * 1024 + 1),
            content_type="image/png",
        )

        form = AvatarUploadForm(
            files={"avatar": upload}
        )

        self.assertFalse(form.is_valid())
        self.assertIn("avatar", form.errors)

    def test_excessive_image_dimensions_are_rejected(self):
        upload = self.make_upload(
            size=(4097, 100)
        )

        form = AvatarUploadForm(
            files={"avatar": upload}
        )

        self.assertFalse(form.is_valid())
        self.assertIn("avatar", form.errors)

    def test_image_is_resized_proportionally(self):
        upload = self.make_upload(
            size=(1600, 1200)
        )

        form = AvatarUploadForm(
            files={"avatar": upload}
        )

        self.assertTrue(form.is_valid(), form.errors)

        with Image.open(
            form.cleaned_data["avatar"]
        ) as image:

            self.assertEqual(
                image.size,
                (512, 384)
            )

    def test_small_images_are_not_enlarged(self):
        upload = self.make_upload(
            size=(200, 150)
        )

        form = AvatarUploadForm(
            files={"avatar": upload}
        )

        self.assertTrue(form.is_valid(), form.errors)

        with Image.open(
            form.cleaned_data["avatar"]
        ) as image:

            self.assertEqual(
                image.size,
                (200, 150)
            )

    def test_original_metadata_is_removed(self):
        metadata = PngInfo()

        metadata.add_text(
            "Description",
            "Private metadata from original image"
        )

        upload = self.make_upload(
            pnginfo=metadata
        )

        form = AvatarUploadForm(
            files={"avatar": upload}
        )

        self.assertTrue(form.is_valid(), form.errors)

        with Image.open(
            form.cleaned_data["avatar"]
        ) as image:

            self.assertNotIn(
                "Description",
                image.info
            )

    def test_transparency_is_preserved(self):
        upload = self.make_upload(
            mode="RGBA"
        )

        form = AvatarUploadForm(
            files={"avatar": upload}
        )

        self.assertTrue(form.is_valid(), form.errors)

        with Image.open(
            form.cleaned_data["avatar"]
        ) as image:

            self.assertEqual(image.mode, "RGBA")
            self.assertEqual(
                image.getpixel((0, 0))[3],
                128
            )

    def test_generated_filename_is_safe_and_unique(self):
        filenames = set()

        for _ in range(2):
            upload = self.make_upload(
                filename="personal_photo.png"
            )

            form = AvatarUploadForm(
                files={"avatar": upload}
            )

            self.assertTrue(
                form.is_valid(),
                form.errors
            )

            filename = form.cleaned_data["avatar"].name

            self.assertRegex(
                filename,
                r"^[0-9a-f]{32}\.png$"
            )

            filenames.add(filename)

        self.assertEqual(len(filenames), 2)

    def test_animated_images_are_rejected(self):
        with BytesIO() as output:
            first = Image.new(
                "RGB", (100, 100), "red"
            )

            second = Image.new(
                "RGB", (100, 100), "blue"
            )

            first.save(
                output,
                format="PNG",
                save_all=True,
                append_images=[second],
                duration=100,
                loop=0,
            )

            upload = SimpleUploadedFile(
                "animated.png",
                output.getvalue(),
                content_type="image/png",
            )

        form = AvatarUploadForm(
            files={"avatar": upload}
        )

        self.assertFalse(form.is_valid())
        self.assertIn("avatar", form.errors)

    def test_exif_orientation_is_corrected(self):
        exif = Image.Exif()

        # EXIF orientation 6 represents a 90-degree
        # clockwise rotation for display.
        exif[274] = 6

        upload = self.make_upload(
            image_format="JPEG",
            filename="profile.jpg",
            size=(300, 200),
            exif=exif,
        )

        form = AvatarUploadForm(
            files={"avatar": upload}
        )

        self.assertTrue(form.is_valid(), form.errors)

        with Image.open(
            form.cleaned_data["avatar"]
        ) as image:

            self.assertEqual(
                image.size,
                (200, 300)
            )

            self.assertNotIn(
                274,
                image.getexif()
            )