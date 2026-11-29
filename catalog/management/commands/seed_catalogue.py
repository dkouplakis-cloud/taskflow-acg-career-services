
"""
Populate the TaskFlow demonstration catalogue.

Preserve existing catalogue records and historical
relationships while introducing validated career services.

Database operations are transactional. Newly created
media files are tracked for cleanup if population fails.
"""

from collections import Counter
from io import BytesIO
from pathlib import Path

from PIL import Image

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError, transaction

from catalog.models import Category, CatalogItem
from catalog.seed_data import (
    EXPECTED_PARENT_CATEGORIES,
    EXISTING_SERVICE_CATEGORY,
    EXISTING_SERVICE_SLUG,
    SERVICES,
    SUBCATEGORIES,
)


# Locate the seed images independently of the current
# terminal working directory.
IMAGE_DIRECTORY = (
    Path(__file__).resolve().parents[2]
    / "seed_assets"
    / "images"
)

EXPECTED_IMAGE_SIZE = (1200, 675)
MAX_IMAGE_BYTES = 5 * 1024 * 1024


class Command(BaseCommand):
    """Import the validated demonstration catalogue."""

    help = (
        "Populate the TaskFlow career services catalogue "
        "without duplicating or replacing existing records."
    )

    requires_migrations_checks = True

    def add_arguments(self, parser):
        """Require an explicit preview or population mode."""

        mode = parser.add_mutually_exclusive_group(
            required=True
        )

        mode.add_argument(
            "--dry-run",
            action="store_true",
            help=(
                "Validate the population process and roll back "
                "all database changes without writing media."
            ),
        )

        mode.add_argument(
            "--apply",
            action="store_true",
            help="Apply the catalogue population changes.",
        )

    def validate_images(self):
        """Load and validate every required seed image."""

        validated_images = {}

        for service in SERVICES:

            path = IMAGE_DIRECTORY / service.image_filename

            if not path.is_file():
                raise CommandError(
                    f"Required image not found: {path.name}"
                )

            if path.stat().st_size > MAX_IMAGE_BYTES:
                raise CommandError(
                    f"Image exceeds the size limit: {path.name}"
                )

            data = path.read_bytes()

            try:

                with Image.open(BytesIO(data)) as image:

                    if image.format != "JPEG":
                        raise ValueError(
                            "Expected a JPEG image."
                        )

                    if image.size != EXPECTED_IMAGE_SIZE:
                        raise ValueError(
                            "Expected dimensions of 1200 x 675."
                        )

                    image.verify()

                # Verify that the complete pixel data decodes.
                with Image.open(BytesIO(data)) as image:
                    image.load()

            except (OSError, ValueError) as error:

                raise CommandError(
                    f"Invalid seed image {path.name}: {error}"
                ) from error

            validated_images[service.slug] = data

        return validated_images

    def get_parent_categories(self):
        """Retrieve the existing active parent categories."""

        parents = {}

        for slug in EXPECTED_PARENT_CATEGORIES:

            category = Category.objects.filter(
                slug=slug,
                parent__isnull=True,
                is_active=True,
            ).first()

            if category is None:

                raise CommandError(
                    f"Required active parent category "
                    f"not found: {slug}"
                )

            parents[slug] = category

        return parents

    def populate_subcategories(self, parents, counts):
        """Create missing subcategories without duplication."""

        categories = {}

        for seed in SUBCATEGORIES:

            parent = parents[seed.parent_slug]

            category = Category.objects.filter(
                slug=seed.slug
            ).first()

            if category is not None:

                # Never silently reuse an unrelated category
                # with a conflicting slug.
                if (
                    category.parent_id != parent.pk
                    or category.name != seed.name
                    or not category.is_active
                ):
                    raise CommandError(
                        f"Conflicting existing category: "
                        f"{seed.slug}"
                    )

                counts["categories_preserved"] += 1

            else:

                category = Category(
                    name=seed.name,
                    slug=seed.slug,
                    description=seed.description,
                    parent=parent,
                    is_active=True,
                )

                category.full_clean()
                category.save()

                counts["categories_created"] += 1

            categories[seed.slug] = category

        return categories

    def preserve_existing_workshop(
        self,
        parents,
        categories,
        counts,
    ):
        """Move the existing CV workshop without recreating it."""

        workshop = CatalogItem.objects.filter(
            slug=EXISTING_SERVICE_SLUG
        ).first()

        if workshop is None:

            raise CommandError(
                "The existing CV Writing Workshop is missing. "
                "Population cannot safely continue."
            )

        if (
            not workshop.image
            or not workshop.image.storage.exists(
                workshop.image.name
            )
        ):
            raise CommandError(
                "The existing CV workshop image is missing."
            )

        if not workshop.is_active or not workshop.is_available:

            raise CommandError(
                "The existing CV workshop must be "
                "active and available."
            )

        target = categories[EXISTING_SERVICE_CATEGORY]

        # A previous successful import requires no change.
        if workshop.category_id == target.pk:

            counts["existing_workshop_preserved"] += 1
            return

        original_parent = parents["career-workshops"]

        # Do not overwrite an unexpected category assignment.
        if workshop.category_id != original_parent.pk:

            raise CommandError(
                "The existing CV workshop belongs to an "
                "unexpected category."
            )

        # Changing the foreign key preserves the primary key,
        # image, ratings, activity and order relationships.
        workshop.category = target

        workshop.full_clean()

        workshop.save(
            update_fields=["category", "updated_at"]
        )

        counts["existing_workshop_reclassified"] += 1

    def populate_services(
        self,
        categories,
        images,
        storage,
        created_files,
        counts,
        dry_run,
    ):
        """Create missing services and preserve existing ones."""

        for seed in SERVICES:

            category = categories[seed.category_slug]

            existing = CatalogItem.objects.filter(
                slug=seed.slug
            ).first()

            if existing is not None:

                # Preserve legitimate existing records.
                # Reject conflicting names or relationships.
                if (
                    existing.name != seed.name
                    or existing.category_id != category.pk
                ):
                    raise CommandError(
                        f"Conflicting existing service: "
                        f"{seed.slug}"
                    )

                if (
                    not existing.image
                    or not storage.exists(existing.image.name)
                ):
                    raise CommandError(
                        f"Existing service image missing: "
                        f"{seed.slug}"
                    )

                counts["services_preserved"] += 1

                continue

            # Use a dedicated namespace for imported media.
            image_name = (
                f"catalog/items/seed/{seed.image_filename}"
            )

            # Never overwrite existing media files or reuse
            # a path already associated with another record.
            if (
                storage.exists(image_name)
                or CatalogItem.objects.filter(
                    image=image_name
                ).exists()
            ):
                raise CommandError(
                    f"Conflicting media path: {image_name}"
                )

            item = CatalogItem(
                name=seed.name,
                slug=seed.slug,
                description=seed.description,
                category=category,
                image=image_name,
                price=seed.price,
                delivery_format=seed.delivery_format,
                target_audience=seed.target_audience,
                duration_minutes=seed.duration_minutes,
                is_active=True,
                is_available=True,
            )

            # Validate model fields and constraints before
            # performing any permanent media operation.
            item.full_clean()

            if not dry_run:

                saved_name = storage.save(
                    image_name,
                    ContentFile(images[seed.slug]),
                    max_length=(
                        CatalogItem._meta
                        .get_field("image")
                        .max_length
                    ),
                )

                # Track only newly created files.
                created_files.append(saved_name)

                if saved_name != image_name:

                    raise CommandError(
                        f"Unexpected storage filename: "
                        f"{saved_name}"
                    )

                item.image = saved_name

            # During a dry run the temporary database record
            # is rolled back, and no image is written.
            item.save()

            counts["services_created"] += 1

    def cleanup_media(self, storage, created_files):
        """Remove newly created media after a failed import."""

        for filename in reversed(created_files):

            try:

                # Never remove a file still referenced
                # by an existing catalogue record.
                if not CatalogItem.objects.filter(
                    image=filename
                ).exists():

                    storage.delete(filename)

            except Exception as error:

                self.stderr.write(
                    self.style.WARNING(
                        f"Manual media cleanup may be required: "
                        f"{filename}: {error}"
                    )
                )

    def handle(self, *args, **options):
        """Validate and execute the catalogue population."""

        dry_run = options["dry_run"]

        storage = (
            CatalogItem._meta
            .get_field("image")
            .storage
        )

        created_files = []
        counts = Counter()

        self.stdout.write(
            "Mode: DRY RUN" if dry_run else "Mode: APPLY"
        )

        images = self.validate_images()

        self.stdout.write(
            f"Validated seed images: {len(images)}"
        )

        try:

            # Ensure the population transaction completes
            # before reporting successful permanent changes.
            with transaction.atomic(durable=True):

                parents = self.get_parent_categories()

                categories = self.populate_subcategories(
                    parents,
                    counts,
                )

                self.preserve_existing_workshop(
                    parents,
                    categories,
                    counts,
                )

                self.populate_services(
                    categories=categories,
                    images=images,
                    storage=storage,
                    created_files=created_files,
                    counts=counts,
                    dry_run=dry_run,
                )

                planned_category_count = (
                    Category.objects.count()
                )

                planned_service_count = (
                    CatalogItem.objects.count()
                )

                if dry_run:

                    # Exercise real model validation and
                    # database constraints without committing.
                    transaction.set_rollback(True)

        except Exception as error:

            # Database rollback does not automatically
            # roll back filesystem operations.
            self.cleanup_media(
                storage,
                created_files,
            )

            if isinstance(error, CommandError):
                raise

            if isinstance(
                error,
                (ValidationError, DatabaseError, OSError),
            ):
                raise CommandError(
                    f"Catalogue population failed: {error}"
                ) from error

            raise

        self.stdout.write("")
        self.stdout.write(
            f"Subcategories created: "
            f"{counts['categories_created']}"
        )
        self.stdout.write(
            f"Subcategories preserved: "
            f"{counts['categories_preserved']}"
        )
        self.stdout.write(
            f"Existing workshop reclassified: "
            f"{counts['existing_workshop_reclassified']}"
        )
        self.stdout.write(
            f"Existing workshop preserved: "
            f"{counts['existing_workshop_preserved']}"
        )
        self.stdout.write(
            f"New services created: "
            f"{counts['services_created']}"
        )
        self.stdout.write(
            f"Existing services preserved: "
            f"{counts['services_preserved']}"
        )
        self.stdout.write(
            f"Planned total categories: "
            f"{planned_category_count}"
        )
        self.stdout.write(
            f"Planned total services: "
            f"{planned_service_count}"
        )
        self.stdout.write(
            f"New media files written: {len(created_files)}"
        )

        if dry_run:

            self.stdout.write(
                self.style.SUCCESS(
                    "Dry run passed. All database changes "
                    "rolled back. No media files written."
                )
            )

        else:

            self.stdout.write(
                self.style.SUCCESS(
                    "Catalogue population completed successfully."
                )
            )