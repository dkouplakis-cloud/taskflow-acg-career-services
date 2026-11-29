
"""
Automated tests for transactional catalogue population.

Verify successful imports, repeatable execution,
historical record preservation and failure recovery.

All media operations use isolated temporary directories.
"""

from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PIL import Image

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError
from django.test import TransactionTestCase, override_settings

from .models import (
    Category,
    CatalogItem,
    CatalogActivity,
    CatalogRating,
    Order,
    OrderItem,
)

from .seed_data import (
    SERVICES,
    SUBCATEGORIES,
    EXISTING_SERVICE_SLUG,
    EXISTING_SERVICE_CATEGORY,
)


class SeedCatalogueTests(TransactionTestCase):
    """
    Verify catalogue population and transactional safety.

    TransactionTestCase allows the management command
    to exercise real database transaction boundaries.
    """

    def setUp(self):
        """Create isolated database records and media."""

        temporary_directory = Path(
            self.enterContext(TemporaryDirectory())
        )

        self.media_root = temporary_directory / "media"
        self.image_directory = temporary_directory / "images"

        self.media_root.mkdir()
        self.image_directory.mkdir()

        self.enterContext(
            override_settings(
                MEDIA_ROOT=str(self.media_root)
            )
        )

        self.enterContext(
            patch(
                "catalog.management.commands."
                "seed_catalogue.IMAGE_DIRECTORY",
                self.image_directory,
            )
        )

        # Create valid, isolated JPEG test fixtures.
        for number, service in enumerate(SERVICES):

            buffer = BytesIO()

            with Image.new(
                "RGB",
                (1200, 675),
                color=(number * 10, 100, 150),
            ) as image:

                image.save(buffer, format="JPEG")

            (
                self.image_directory
                / service.image_filename
            ).write_bytes(buffer.getvalue())

        # Reproduce the existing catalogue structure.
        self.workshops = Category.objects.create(
            name="Career Workshops",
            slug="career-workshops",
        )

        self.advising = Category.objects.create(
            name="Career Advising",
            slug="career-advising",
        )

        self.events = Category.objects.create(
            name="Employer Events",
            slug="employer-events",
        )

        # Create the original workshop's media file.
        original_image = (
            self.media_root
            / "catalog/items/CV_Workshop.jpg"
        )

        original_image.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        original_image.write_bytes(
            (
                self.image_directory
                / SERVICES[0].image_filename
            ).read_bytes()
        )

        self.workshop = CatalogItem.objects.create(
            name="CV Writing Workshop",
            slug=EXISTING_SERVICE_SLUG,
            category=self.workshops,
            description="Original workshop description.",
            image="catalog/items/CV_Workshop.jpg",
            is_active=True,
            is_available=True,
        )

        self.original_workshop_id = self.workshop.pk
        self.original_image_name = self.workshop.image.name

    def run_population(self, mode):
        """Execute the command and capture its output."""

        output = StringIO()

        call_command(
            "seed_catalogue",
            mode,
            stdout=output,
        )

        return output.getvalue()

    def snapshot(self):
        """
        Capture catalogue records and media contents.

        Compare snapshots to detect unintended changes
        following dry runs or failed imports.
        """

        return {
            "categories": list(
                Category.objects.order_by("pk").values()
            ),
            "items": list(
                CatalogItem.objects.order_by("pk").values()
            ),
            "media": {
                path.relative_to(
                    self.media_root
                ).as_posix(): path.read_bytes()

                for path in self.media_root.rglob("*")
                if path.is_file()
            },
        }

    def test_dry_run_does_not_modify_database_or_media(self):
        """Validate population without permanent changes."""

        before = self.snapshot()

        output = self.run_population("--dry-run")

        self.assertIn(
            "Subcategories created: 9",
            output,
        )

        self.assertIn(
            "New services created: 19",
            output,
        )

        self.assertIn(
            "Planned total services: 20",
            output,
        )

        self.assertIn(
            "New media files written: 0",
            output,
        )

        self.assertEqual(self.snapshot(), before)

    def test_apply_populates_complete_catalogue(self):
        """Create every planned subcategory and service."""

        output = self.run_population("--apply")

        self.assertEqual(Category.objects.count(), 12)
        self.assertEqual(CatalogItem.objects.count(), 20)

        for seed in SUBCATEGORIES:

            with self.subTest(category=seed.slug):

                category = Category.objects.get(
                    slug=seed.slug
                )

                self.assertEqual(
                    category.parent.slug,
                    seed.parent_slug,
                )

                self.assertTrue(category.is_active)

        for seed in SERVICES:

            with self.subTest(service=seed.slug):

                item = CatalogItem.objects.get(
                    slug=seed.slug
                )

                self.assertEqual(
                    item.category.slug,
                    seed.category_slug,
                )

                self.assertEqual(item.name, seed.name)
                self.assertEqual(item.price, seed.price)

                self.assertEqual(
                    item.delivery_format,
                    seed.delivery_format,
                )

                self.assertEqual(
                    item.duration_minutes,
                    seed.duration_minutes,
                )

                self.assertEqual(
                    item.target_audience,
                    seed.target_audience,
                )

                self.assertTrue(item.is_active)
                self.assertTrue(item.is_available)

                self.assertTrue(
                    item.image.storage.exists(
                        item.image.name
                    )
                )

                self.assertEqual(
                    (
                        self.media_root / item.image.name
                    ).read_bytes(),
                    (
                        self.image_directory
                        / seed.image_filename
                    ).read_bytes(),
                )

        self.assertIn(
            "New media files written: 19",
            output,
        )

        self.assertEqual(
            len(self.snapshot()["media"]),
            20,
        )

    def test_existing_workshop_relationships_are_preserved(self):
        """Preserve ratings, activity, orders and identity."""

        User = get_user_model()

        student = User.objects.create_user(
            username="seed_catalogue_student"
        )

        rating = CatalogRating.objects.create(
            user=student,
            item=self.workshop,
            score=5,
        )

        activity = CatalogActivity.objects.create(
            user=student,
            item=self.workshop,
            activity_type=CatalogActivity.ActivityType.VIEW,
        )

        order = Order.objects.create(user=student)

        order_item = OrderItem.objects.create(
            order=order,
            catalog_item=self.workshop,
            item_name=self.workshop.name,
            quantity=1,
            unit_price=self.workshop.price,
        )

        original_media = (
            self.media_root / self.original_image_name
        ).read_bytes()

        self.run_population("--apply")

        self.workshop.refresh_from_db()
        rating.refresh_from_db()
        activity.refresh_from_db()
        order_item.refresh_from_db()

        self.assertEqual(
            self.workshop.pk,
            self.original_workshop_id,
        )

        self.assertEqual(
            self.workshop.category.slug,
            EXISTING_SERVICE_CATEGORY,
        )

        self.assertEqual(
            self.workshop.image.name,
            self.original_image_name,
        )

        self.assertEqual(
            self.workshop.description,
            "Original workshop description.",
        )

        self.assertEqual(
            rating.item_id,
            self.original_workshop_id,
        )

        self.assertEqual(rating.score, 5)

        self.assertEqual(
            activity.item_id,
            self.original_workshop_id,
        )

        self.assertEqual(
            order_item.catalog_item_id,
            self.original_workshop_id,
        )

        self.assertEqual(
            order_item.order_id,
            order.pk,
        )

        self.assertEqual(
            (
                self.media_root
                / self.original_image_name
            ).read_bytes(),
            original_media,
        )

    def test_repeated_apply_preserves_existing_records(self):
        """Prevent duplicates and preserve legitimate edits."""

        self.run_population("--apply")

        # Simulate a later administrator modification.
        item = CatalogItem.objects.get(
            slug=SERVICES[0].slug
        )

        item.description = "Updated by an administrator."

        item.save(update_fields=["description"])

        before = self.snapshot()

        output = self.run_population("--apply")

        self.assertEqual(self.snapshot(), before)

        self.assertIn(
            "Subcategories preserved: 9",
            output,
        )

        self.assertIn(
            "Existing services preserved: 19",
            output,
        )

        self.assertIn(
            "New media files written: 0",
            output,
        )

    def test_missing_image_prevents_population(self):
        """Reject an incomplete source image collection."""

        (
            self.image_directory
            / SERVICES[0].image_filename
        ).unlink()

        before = self.snapshot()

        with self.assertRaisesMessage(
            CommandError,
            "Required image not found",
        ):

            self.run_population("--apply")

        self.assertEqual(self.snapshot(), before)

    def test_invalid_image_prevents_population(self):
        """Reject unreadable or invalid image contents."""

        (
            self.image_directory
            / SERVICES[0].image_filename
        ).write_bytes(b"Invalid JPEG contents")

        before = self.snapshot()

        with self.assertRaisesMessage(
            CommandError,
            "Invalid seed image",
        ):

            self.run_population("--apply")

        self.assertEqual(self.snapshot(), before)

    def test_missing_parent_category_prevents_population(self):
        """Require the original parent category structure."""

        self.events.delete()

        before = self.snapshot()

        with self.assertRaisesMessage(
            CommandError,
            "Required active parent category",
        ):

            self.run_population("--apply")

        self.assertEqual(self.snapshot(), before)

    def test_conflicting_category_prevents_population(self):
        """Never overwrite unrelated category records."""

        Category.objects.create(
            name="Unrelated Existing Category",
            slug=SUBCATEGORIES[-1].slug,
            parent=self.workshops,
        )

        before = self.snapshot()

        with self.assertRaisesMessage(
            CommandError,
            "Conflicting existing category",
        ):

            self.run_population("--apply")

        self.assertEqual(self.snapshot(), before)

    def test_conflicting_media_path_preserves_existing_file(self):
        """Prevent media overwrites and clean up partial imports."""

        conflicting_file = (
            self.media_root
            / "catalog/items/seed"
            / SERVICES[-1].image_filename
        )

        conflicting_file.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        conflicting_file.write_bytes(
            b"Existing file must not be overwritten."
        )

        before = self.snapshot()

        with self.assertRaisesMessage(
            CommandError,
            "Conflicting media path",
        ):

            self.run_population("--apply")

        self.assertEqual(self.snapshot(), before)

    def test_database_failure_rolls_back_records_and_media(self):
        """Remove partial database and filesystem changes."""

        before = self.snapshot()

        original_save = CatalogItem.save

        def fail_on_second_service(instance, *args, **kwargs):
            """
            Simulate a database failure after earlier
            services and media files have been created.
            """

            if instance.slug == SERVICES[1].slug:

                raise DatabaseError(
                    "Simulated catalogue persistence failure."
                )

            return original_save(
                instance,
                *args,
                **kwargs,
            )

        with patch.object(
            CatalogItem,
            "save",
            autospec=True,
            side_effect=fail_on_second_service,
        ):

            with self.assertRaisesMessage(
                CommandError,
                "Catalogue population failed",
            ):

                self.run_population("--apply")

        self.assertEqual(self.snapshot(), before)