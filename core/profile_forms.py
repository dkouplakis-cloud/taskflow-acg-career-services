
"""
Self-service profile forms for TaskFlow.

Allow authenticated users to update personal information
without exposing account roles, authentication privileges
or workspace authorization.
"""

from io import BytesIO
from uuid import uuid4

from django import forms
from django.core.files.base import ContentFile
from django.core.validators import FileExtensionValidator

from PIL import Image, ImageOps


class ProfileDetailsForm(forms.Form):
    """
    Validate editable personal profile information.

    Persistence is handled separately by the profile view
    so that only explicitly authorized fields are updated.
    """

    first_name = forms.CharField(
        label="First name",
        required=True,
        max_length=150,
        strip=True,
        widget=forms.TextInput(
            attrs={
                "class": "form-control",
                "placeholder": "Enter your first name",
                "autocomplete": "given-name",
            }
        ),
    )

    last_name = forms.CharField(
        label="Last name",
        required=True,
        max_length=150,
        strip=True,
        widget=forms.TextInput(
            attrs={
                "class": "form-control",
                "placeholder": "Enter your last name",
                "autocomplete": "family-name",
            }
        ),
    )

    bio = forms.CharField(
        label="About me",
        required=False,
        max_length=1000,
        strip=True,
        widget=forms.Textarea(
            attrs={
                "class": "form-control",
                "rows": 5,
                "placeholder": (
                    "Tell us a little about yourself, "
                    "your interests and career aspirations."
                ),
            }
        ),
        help_text="Maximum 1,000 characters.",
    )

class AvatarUploadForm(forms.Form):
    """
    Validate and normalize uploaded profile pictures.

    Only newly generated image content is returned for
    storage. Original filenames and metadata are discarded.
    """

    MAX_UPLOAD_SIZE = 5 * 1024 * 1024
    MAX_IMAGE_DIMENSION = 4096
    MAX_AVATAR_DIMENSION = 512

    ALLOWED_FORMATS = ("JPEG", "PNG", "WEBP")

    avatar = forms.FileField(
        label="Profile picture",
        required=True,
        validators=[
            FileExtensionValidator(
                allowed_extensions=[
                    "jpg",
                    "jpeg",
                    "png",
                    "webp",
                ]
            )
        ],
        widget=forms.FileInput(
            attrs={
                "class": "form-control",
                "accept": ".jpg,.jpeg,.png,.webp",
            }
        ),
        help_text=(
            "JPEG, PNG or WebP. Maximum file size: 5 MiB. "
            "Maximum dimensions: 4096 × 4096 pixels."
        ),
    )

    def clean_avatar(self):
        """
        Return a validated, resized and re-encoded image.
        """

        uploaded_file = self.cleaned_data["avatar"]

        # Reject oversized uploads before image decoding.
        if uploaded_file.size > self.MAX_UPLOAD_SIZE:
            raise forms.ValidationError(
                "The profile picture must not exceed 5 MiB."
            )

        try:
            # Read a bounded amount of uploaded content.
            uploaded_file.seek(0)

            image_data = uploaded_file.read(
                self.MAX_UPLOAD_SIZE + 1
            )

            if len(image_data) > self.MAX_UPLOAD_SIZE:
                raise forms.ValidationError(
                    "The profile picture must not exceed 5 MiB."
                )

            # Inspect the actual image format and dimensions,
            # independently of the supplied MIME type.
            with Image.open(
                BytesIO(image_data),
                formats=self.ALLOWED_FORMATS
            ) as source:

                width, height = source.size

                if (
                    width > self.MAX_IMAGE_DIMENSION
                    or height > self.MAX_IMAGE_DIMENSION
                    or width < 1
                    or height < 1
                ):
                    raise forms.ValidationError(
                        "Image dimensions must not exceed "
                        "4096 × 4096 pixels."
                    )

                # Profile pictures must be static images.
                if (
                    getattr(source, "is_animated", False)
                    or getattr(source, "n_frames", 1) != 1
                ):
                    raise forms.ValidationError(
                        "Animated profile pictures "
                        "are not supported."
                    )

                # Check the integrity of the uploaded image.
                source.verify()

            # Pillow requires reopening an image after verify().
            with Image.open(
                BytesIO(image_data),
                formats=self.ALLOWED_FORMATS
            ) as source:

                # Fully decode the image to detect invalid
                # or incomplete image data.
                source.load()

                # Preserve the correct orientation of
                # photographs taken with mobile devices.
                normalized = ImageOps.exif_transpose(source)

                # Preserve transparency where present.
                has_transparency = (
                    "A" in normalized.getbands()
                    or "transparency" in normalized.info
                )

                mode = "RGBA" if has_transparency else "RGB"

                normalized = normalized.convert(mode)

                # Resize proportionally without enlarging
                # images that are already sufficiently small.
                normalized.thumbnail(
                    (
                        self.MAX_AVATAR_DIMENSION,
                        self.MAX_AVATAR_DIMENSION,
                    ),
                    Image.Resampling.LANCZOS,
                )

                # Construct a fresh image using decoded pixels.
                # Do not copy metadata from the original upload.
                clean_image = Image.new(
                    mode,
                    normalized.size
                )

                clean_image.paste(normalized)

                # Store only newly generated PNG content.
                with BytesIO() as output:
                    clean_image.save(
                        output,
                        format="PNG"
                    )

                    normalized_data = output.getvalue()

        except (
            OSError,
            ValueError,
            SyntaxError,
            EOFError,
            Image.DecompressionBombError,
        ) as error:

            raise forms.ValidationError(
                "Upload a valid JPEG, PNG or WebP image."
            ) from error

        # Never use the original uploaded filename.
        filename = f"{uuid4().hex}.png"

        return ContentFile(
            normalized_data,
            name=filename
        )