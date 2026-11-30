
"""
Concurrent catalogue rating tests for TaskFlow.

Use independent database connections to verify
transactional consistency, rating uniqueness,
account isolation and controlled SQLite contention.
"""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier
from time import sleep
from unittest import skipUnless

from django.contrib.auth import get_user_model
from django.db import (
    close_old_connections,
    connection,
    connections,
)
from django.test import TransactionTestCase

from core.account_identity import (
    AccountIdentityBusyError,
    account_identity_transaction,
)
from core.models import UserProfile

from .models import (
    CatalogItem,
    CatalogRating,
    Category,
)
from .rating_forms import CatalogRatingForm
from .rating_services import (
    get_rating_summary,
    save_catalog_rating,
)


class RatingConcurrencyTests(TransactionTestCase):
    """
    Verify rating consistency across independent
    database connections and concurrent submissions.
    """

    def setUp(self):

        User = get_user_model()

        self.student = User.objects.create_user(
            username="concurrent_rating_student",
            email="concurrent.rating@example.com",
            password="ConcurrencyTestPassword123!",
        )

        self.other_student = User.objects.create_user(
            username="other_concurrent_student",
            email="other.concurrent@example.com",
            password="OtherConcurrencyPassword123!",
        )

        self.profile, _ = UserProfile.objects.get_or_create(
            user=self.student,
            defaults={
                "role": UserProfile.Role.REGULAR,
            },
        )

        self.other_profile, _ = (
            UserProfile.objects.get_or_create(
                user=self.other_student,
                defaults={
                    "role": UserProfile.Role.REGULAR,
                },
            )
        )

        self.category = Category.objects.create(
            name="Interview Skills",
            slug="interview-skills",
            is_active=True,
        )

        self.item = CatalogItem.objects.create(
            name="Interview Preparation Workshop",
            slug="interview-preparation-workshop",
            category=self.category,
            description="Interview preparation service.",
            image="catalog/items/concurrency-test.jpg",
            price=Decimal("0.00"),
            delivery_format="in_person",
            is_active=True,
            is_available=True,
        )

        # Ensure the shared account identity lock exists
        # before starting concurrent transactions.
        with account_identity_transaction():
            pass

    @staticmethod
    def submit_rating(
        *,
        actor,
        session_generation,
        slug,
        score,
        barrier=None,
        retry_on_busy=True,
    ):
        """
        Submit a rating using the worker thread's
        independent database connection.

        Retry only explicitly recognized database
        contention errors when retries are enabled.
        """

        close_old_connections()

        try:

            form = CatalogRatingForm(
                data={"score": str(score)},
            )

            if not form.is_valid():

                raise AssertionError(
                    f"Invalid rating form: {form.errors}"
                )

            # Synchronize workers immediately before
            # their first persistence attempt.
            if barrier is not None:

                barrier.wait(timeout=10)

            max_attempts = (
                10 if retry_on_busy else 1
            )

            for attempt in range(max_attempts):

                try:

                    rating, created = save_catalog_rating(
                        actor=actor,
                        session_generation=session_generation,
                        slug=slug,
                        form=form,
                    )

                    return (
                        rating.pk,
                        rating.score,
                        created,
                    )

                except AccountIdentityBusyError:

                    if attempt == max_attempts - 1:
                        raise

                    # Allow the competing transaction
                    # to release the SQLite write lock.
                    sleep(0.05 * (attempt + 1))

        finally:

            # Release the worker's database resources.
            connections.close_all()

    def run_concurrent_submissions(
        self,
        *,
        first_actor,
        first_generation,
        first_score,
        second_actor,
        second_generation,
        second_score,
    ):
        """
        Start two rating submissions concurrently.
        """

        barrier = Barrier(2)

        with ThreadPoolExecutor(
            max_workers=2,
        ) as executor:

            first = executor.submit(
                self.submit_rating,
                actor=first_actor,
                session_generation=first_generation,
                slug=self.item.slug,
                score=first_score,
                barrier=barrier,
            )

            second = executor.submit(
                self.submit_rating,
                actor=second_actor,
                session_generation=second_generation,
                slug=self.item.slug,
                score=second_score,
                barrier=barrier,
            )

            return [
                first.result(timeout=60),
                second.result(timeout=60),
            ]

    def test_concurrent_same_account_creates_one_rating(self):

        results = self.run_concurrent_submissions(
            first_actor=self.student,
            first_generation=self.profile.session_generation,
            first_score=4,
            second_actor=self.student,
            second_generation=self.profile.session_generation,
            second_score=5,
        )

        ratings = CatalogRating.objects.filter(
            user=self.student,
            item=self.item,
        )

        # Exactly one database record must exist.
        self.assertEqual(ratings.count(), 1)

        rating = ratings.get()

        # Both submissions must refer to the same record.
        self.assertEqual(
            {result[0] for result in results},
            {rating.pk},
        )

        # Exactly one submission creates the record.
        # The competing submission updates it.
        self.assertCountEqual(
            [result[2] for result in results],
            [True, False],
        )

        update_result = next(
            result
            for result in results
            if not result[2]
        )

        self.assertEqual(
            rating.score,
            update_result[1],
        )

        self.assertEqual(
            get_rating_summary(item_id=self.item.pk),
            {
                "average": float(rating.score),
                "count": 1,
            },
        )

    def test_concurrent_different_accounts_remain_isolated(self):

        results = self.run_concurrent_submissions(
            first_actor=self.student,
            first_generation=self.profile.session_generation,
            first_score=4,
            second_actor=self.other_student,
            second_generation=(
                self.other_profile.session_generation
            ),
            second_score=5,
        )

        ratings = CatalogRating.objects.filter(
            item=self.item,
        )

        self.assertEqual(ratings.count(), 2)

        self.assertEqual(
            ratings.get(user=self.student).score,
            4,
        )

        self.assertEqual(
            ratings.get(user=self.other_student).score,
            5,
        )

        self.assertTrue(
            all(result[2] for result in results)
        )

        self.assertEqual(
            get_rating_summary(item_id=self.item.pk),
            {
                "average": 4.5,
                "count": 2,
            },
        )

    def test_concurrent_updates_preserve_existing_review(self):

        existing = CatalogRating.objects.create(
            user=self.student,
            item=self.item,
            score=3,
            review="Existing written career service review.",
        )

        results = self.run_concurrent_submissions(
            first_actor=self.student,
            first_generation=self.profile.session_generation,
            first_score=4,
            second_actor=self.student,
            second_generation=self.profile.session_generation,
            second_score=5,
        )

        existing.refresh_from_db()

        self.assertEqual(
            CatalogRating.objects.filter(
                user=self.student,
                item=self.item,
            ).count(),
            1,
        )

        self.assertEqual(
            {result[0] for result in results},
            {existing.pk},
        )

        self.assertFalse(
            any(result[2] for result in results)
        )

        self.assertIn(
            existing.score,
            (4, 5),
        )

        self.assertEqual(
            existing.review,
            "Existing written career service review.",
        )

    @skipUnless(
        connection.vendor == "sqlite",
        "SQLite-specific database contention test.",
    )
    def test_held_write_lock_produces_controlled_busy_error(self):

        # Hold the shared identity write lock in the
        # main connection while another connection
        # attempts to persist a rating.
        with account_identity_transaction():

            with ThreadPoolExecutor(
                max_workers=1,
            ) as executor:

                pending = executor.submit(
                    self.submit_rating,
                    actor=self.student,
                    session_generation=(
                        self.profile.session_generation
                    ),
                    slug=self.item.slug,
                    score=5,
                    retry_on_busy=False,
                )

                with self.assertRaises(
                    AccountIdentityBusyError,
                ):

                    pending.result(timeout=30)

        # The failed transaction must leave no rating.
        self.assertFalse(
            CatalogRating.objects.filter(
                user=self.student,
                item=self.item,
            ).exists()
        )

        # A subsequent submission must succeed after
        # the competing transaction releases its lock.
        form = CatalogRatingForm(
            data={"score": "5"},
        )

        rating, created = save_catalog_rating(
            actor=self.student,
            session_generation=self.profile.session_generation,
            slug=self.item.slug,
            form=form,
        )

        self.assertTrue(created)
        self.assertEqual(rating.score, 5)

        self.assertEqual(
            CatalogRating.objects.filter(
                user=self.student,
                item=self.item,
            ).count(),
            1,
        )