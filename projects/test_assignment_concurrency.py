
"""
Concurrent workspace assignment tests for TaskFlow.

Verify that project team changes and task assignments
cannot invalidate one another across database connections.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from unittest import skipUnless

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.messages.storage.fallback import FallbackStorage
from django.contrib.sessions.middleware import SessionMiddleware
from django.db import (
    close_old_connections,
    connection,
    connections,
)
from django.test import RequestFactory, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from core.account_identity import account_identity_transaction
from core.models import TeamMember
from core.session_security import SESSION_GENERATION_KEY

from tasks.models import Task
from tasks.views import task_create

from .models import Project, ProjectAccess
from .views import project_update


@skipUnless(
    connection.vendor == "sqlite",
    "SQLite-specific workspace contention tests.",
)
class AssignmentConcurrencyTests(TransactionTestCase):
    """Verify assignment integrity across database connections."""

    def setUp(self):

        User = get_user_model()

        self.staff = User.objects.create_user(
            username="concurrent_workspace_staff",
            email="concurrent.staff@example.com",
        )

        self.contributor = User.objects.create_user(
            username="concurrent_workspace_contributor",
            email="concurrent.contributor@example.com",
        )

        staff_group, _ = Group.objects.get_or_create(
            name="Career Services Staff"
        )

        contributor_group, _ = Group.objects.get_or_create(
            name="Career Services Student Assistants"
        )

        self.staff.groups.add(staff_group)

        self.contributor.groups.add(contributor_group)

        # Create independent fixtures so these tests do
        # not depend on roster records surviving a flush.
        self.manager = TeamMember.objects.create(
            full_name="Concurrency Project Manager",
            job_title="Project Manager",
            is_active=True,
        )

        self.collaborator = TeamMember.objects.create(
            full_name="Concurrency Project Collaborator",
            job_title="Project Collaborator",
            is_active=True,
        )

        self.project = Project.objects.create(
            owner=self.staff,
            name="Concurrent Assignment Project",
            description="Workspace concurrency fixture.",
            status=Project.Status.ACTIVE,
            project_manager=self.manager,
            deadline=timezone.localdate() + timedelta(days=14),
        )

        self.project.collaborators.add(
            self.collaborator
        )

        ProjectAccess.objects.create(
            project=self.project,
            user=self.contributor,
            access_level=ProjectAccess.AccessLevel.CONTRIBUTOR,
        )

        self.staff_generation = (
            self.staff.profile.session_generation
        )

        self.contributor_generation = (
            self.contributor.profile.session_generation
        )

        self.task_due_date = (
            timezone.localdate() + timedelta(days=7)
        )

        # Ensure the singleton synchronization record
        # exists before starting concurrent operations.
        with account_identity_transaction():
            pass

    def build_request(self, *, url, data, actor, generation):
        """
        Construct an authenticated POST request for the
        decorated workspace view.
        """

        request = RequestFactory().post(
            url,
            data=data,
        )

        SessionMiddleware(
            lambda request: None
        ).process_request(request)

        request.user = actor

        request.session[SESSION_GENERATION_KEY] = (
            generation
        )

        request._messages = FallbackStorage(request)

        return request

    def remove_participant(self):
        """Submit a staff request to remove the collaborator."""

        url = reverse(
            "projects:project_update",
            args=[self.project.pk],
        )

        request = self.build_request(
            url=url,
            actor=self.staff,
            generation=self.staff_generation,
            data={
                "name": self.project.name,
                "description": self.project.description,
                "status": Project.Status.ACTIVE,
                "deadline": self.project.deadline.isoformat(),
                "project_manager": self.manager.pk,
                "collaborators": [],
            },
        )

        return project_update(
            request,
            project_id=self.project.pk,
        )

    def assign_task(self):
        """Submit a Contributor task assignment request."""

        url = reverse(
            "projects:task_create",
            args=[self.project.pk],
        )

        request = self.build_request(
            url=url,
            actor=self.contributor,
            generation=self.contributor_generation,
            data={
                "name": "Concurrent Assignment Task",
                "description": "Concurrent task fixture.",
                "status": Task.Status.PENDING,
                "priority": Task.Priority.MEDIUM,
                "due_date": self.task_due_date.isoformat(),
                "assignee": self.collaborator.pk,
            },
        )

        return task_create(
            request,
            project_id=self.project.pk,
        )

    @staticmethod
    def execute_worker(operation):
        """Execute using the worker's independent connection."""

        close_old_connections()

        try:

            return operation()

        finally:

            # Release only this worker's connections.
            connections.close_all()

    def run_competing_operations(
        self,
        *,
        first_operation,
        second_operation,
    ):
        """
        Hold the first operation's transaction open while
        another connection attempts a competing write.

        Retry the rejected operation after the first
        transaction has committed.
        """

        with ThreadPoolExecutor(
            max_workers=1
        ) as executor:

            with account_identity_transaction():

                first_response = first_operation()

                self.assertEqual(
                    first_response.status_code,
                    302,
                )

                # The first transaction is still open.
                # A separate database connection attempts
                # the competing workspace mutation.
                pending = executor.submit(
                    self.execute_worker,
                    second_operation,
                )

                busy_response = pending.result(
                    timeout=30
                )

                self.assertEqual(
                    busy_response.status_code,
                    503,
                )

                self.assertEqual(
                    busy_response.headers["Retry-After"],
                    "1",
                )

                self.assertContains(
                    busy_response,
                    "The workspace is temporarily busy.",
                    status_code=503,
                )

            # The first transaction has now committed.
            # The second operation must validate against
            # the newly persisted database state.
            pending_retry = executor.submit(
                self.execute_worker,
                second_operation,
            )

            retry_response = pending_retry.result(
                timeout=30
            )

        return retry_response

    def test_participant_removal_prevents_competing_assignment(self):
        """
        When participant removal wins, the competing
        task assignment must be rejected.
        """

        response = self.run_competing_operations(
            first_operation=self.remove_participant,
            second_operation=self.assign_task,
        )

        self.assertEqual(
            response.status_code,
            200,
        )

        self.assertContains(
            response,
            "Select a valid choice.",
        )

        self.assertFalse(
            self.project.collaborators.filter(
                pk=self.collaborator.pk
            ).exists()
        )

        self.assertFalse(
            Task.objects.filter(
                project=self.project
            ).exists()
        )

    def test_task_assignment_prevents_competing_participant_removal(self):
        """
        When task assignment wins, the competing
        participant removal must be rejected.
        """

        response = self.run_competing_operations(
            first_operation=self.assign_task,
            second_operation=self.remove_participant,
        )

        self.assertEqual(
            response.status_code,
            200,
        )

        self.assertContains(
            response,
            "Reassign those tasks",
        )

        self.assertTrue(
            self.project.collaborators.filter(
                pk=self.collaborator.pk
            ).exists()
        )

        tasks = Task.objects.filter(
            project=self.project
        )

        self.assertEqual(tasks.count(), 1)

        self.assertEqual(
            tasks.get().assignee_id,
            self.collaborator.pk,
        )