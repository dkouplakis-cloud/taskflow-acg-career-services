"""Project deletion uses the existing workspace authorization and lock."""
from contextlib import contextmanager
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db.models import F
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape

from core.account_identity import AccountIdentityBusyError
from core.models import TeamMember, UserProfile
from projects.models import Project, ProjectAccess
from tasks.models import Task


class ProjectDeletionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model()
        cls.staff = users.objects.create_user(username="delete_staff")
        cls.owner = users.objects.create_user(username="delete_owner")
        cls.viewer = users.objects.create_user(username="delete_viewer")
        cls.contributor = users.objects.create_user(username="delete_contributor")
        cls.student = users.objects.create_user(username="delete_student")
        cls.superuser = users.objects.create_superuser(username="delete_superuser")
        staff, _ = Group.objects.get_or_create(name="Career Services Staff")
        faculty, _ = Group.objects.get_or_create(name="Authorized Faculty")
        assistants, _ = Group.objects.get_or_create(name="Career Services Student Assistants")
        cls.staff.groups.add(staff)
        cls.owner.groups.add(staff)
        cls.viewer.groups.add(faculty)
        cls.contributor.groups.add(assistants)
        cls.manager = TeamMember.objects.create(full_name="Deletion Test Manager", job_title="Manager")
        cls.member = TeamMember.objects.create(full_name="Deletion Test Collaborator", job_title="Coordinator")
        cls.project = Project.objects.create(name="Disposable Project", owner=cls.owner, project_manager=cls.manager)
        cls.project.collaborators.add(cls.member)
        cls.other = Project.objects.create(name="Other Project", owner=cls.owner)
        cls.task = Task.objects.create(name="Target Task", project=cls.project, assignee=cls.member, due_date=timezone.localdate())
        cls.other_task = Task.objects.create(name="Other Task", project=cls.other, due_date=timezone.localdate())
        cls.grant = ProjectAccess.objects.create(project=cls.project, user=cls.viewer, access_level="viewer")
        ProjectAccess.objects.create(project=cls.project, user=cls.contributor, access_level="contributor")
        cls.other_grant = ProjectAccess.objects.create(project=cls.other, user=cls.viewer, access_level="viewer")

    def setUp(self):
        self.url = reverse("projects:project_delete", args=[self.project.pk])
        self.detail = reverse("projects:project_detail", args=[self.project.pk])
        self.client.force_login(self.staff)

    def assert_target_preserved(self):
        self.assertTrue(Project.objects.filter(pk=self.project.pk).exists())
        self.assertTrue(Task.objects.filter(pk=self.task.pk).exists())
        self.assertTrue(ProjectAccess.objects.filter(pk=self.grant.pk).exists())

    def test_staff_get_confirmation_is_read_only(self):
        response = self.client.get(self.url)
        self.assertContains(response, "Permanent deletion")
        self.assertContains(response, self.project.name)
        self.assertContains(response, "csrfmiddlewaretoken")
        self.assertEqual(response.context["task_count"], 1)
        self.assertEqual(response.context["access_count"], 2)
        self.assertContains(response, f'href="{self.detail}"')
        self.assert_target_preserved()

    def test_staff_can_delete_project_owned_by_other_staff(self):
        response = self.client.post(self.url, {"confirm_delete": "yes"}, follow=True)
        self.assertRedirects(response, reverse("projects:project_list"))
        self.assertContains(response, "was deleted successfully")
        self.assertFalse(Project.objects.filter(pk=self.project.pk).exists())
        self.assertFalse(Task.objects.filter(pk=self.task.pk).exists())
        self.assertFalse(ProjectAccess.objects.filter(project_id=self.project.pk).exists())
        self.assertFalse(Project.collaborators.through.objects.filter(project_id=self.project.pk).exists())
        self.assertTrue(Project.objects.filter(pk=self.other.pk).exists())
        self.assertTrue(Task.objects.filter(pk=self.other_task.pk).exists())
        self.assertTrue(ProjectAccess.objects.filter(pk=self.other_grant.pk).exists())
        self.assertTrue(TeamMember.objects.filter(pk=self.manager.pk).exists())
        self.assertTrue(TeamMember.objects.filter(pk=self.member.pk).exists())
        self.assertTrue(get_user_model().objects.filter(pk=self.owner.pk).exists())
        self.assertTrue(get_user_model().objects.filter(pk=self.viewer.pk).exists())

    def test_missing_invalid_or_duplicate_confirmation_is_rejected(self):
        for data in ({}, {"confirm_delete": "no"}, {"confirm_delete": ["yes", "yes"]}):
            with self.subTest(data=data):
                self.assertEqual(self.client.post(self.url, data).status_code, 400)
                self.assert_target_preserved()

    def test_unauthorized_accounts_cannot_confirm_or_delete(self):
        for user in (self.viewer, self.contributor, self.student, self.superuser):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                self.assertEqual(self.client.get(self.url).status_code, 403)
                self.assertEqual(self.client.post(self.url, {"confirm_delete": "yes"}).status_code, 403)
                self.assert_target_preserved()

    def test_anonymous_requests_redirect(self):
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)
        self.assertEqual(self.client.post(self.url, {"confirm_delete": "yes"}).status_code, 302)
        self.assert_target_preserved()

    def test_button_is_staff_only(self):
        link = f'href="{self.url}"'
        self.assertContains(self.client.get(self.detail), link)
        for user in (self.viewer, self.contributor):
            self.client.force_login(user)
            self.assertNotContains(self.client.get(self.detail), link)

    def test_unsupported_methods_and_unknown_project(self):
        self.assertEqual(self.client.delete(self.url).status_code, 405)
        self.assertEqual(self.client.put(self.url).status_code, 405)
        missing = reverse("projects:project_delete", args=[99999999])
        self.assertEqual(self.client.get(missing).status_code, 404)
        self.assertEqual(self.client.post(missing, {"confirm_delete": "yes"}).status_code, 404)
        self.assert_target_preserved()

    def test_csrf_required_and_valid_token_allows_deletion(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.staff)
        self.assertEqual(client.get(self.url).status_code, 200)
        self.assertEqual(client.post(self.url, {"confirm_delete": "yes"}).status_code, 403)
        self.assert_target_preserved()
        token = client.cookies["csrftoken"].value
        response = client.post(self.url, {"confirm_delete": "yes", "csrfmiddlewaretoken": token})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Project.objects.filter(pk=self.project.pk).exists())

    def test_session_revocation_after_lock_blocks_deletion(self):
        @contextmanager
        def simulated_lock():
            UserProfile.objects.filter(user=self.staff).update(session_generation=F("session_generation") + 1)
            yield

        with patch("projects.transactions.account_identity_transaction", side_effect=simulated_lock):
            response = self.client.post(self.url, {"confirm_delete": "yes"})
        self.assertEqual(response.status_code, 403)
        self.assert_target_preserved()

    def test_contention_returns_retryable_response(self):
        with patch("projects.transactions.account_identity_transaction", side_effect=AccountIdentityBusyError):
            response = self.client.post(self.url, {"confirm_delete": "yes"})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.headers["Retry-After"], "1")
        self.assert_target_preserved()

    def test_failure_after_delete_rolls_back_cascade(self):
        original = Project.delete

        def fail_after_delete(project, *args, **kwargs):
            original(project, *args, **kwargs)
            raise RuntimeError("Simulated post-delete failure")

        with patch.object(Project, "delete", fail_after_delete):
            with self.assertRaisesMessage(RuntimeError, "Simulated post-delete failure"):
                self.client.post(self.url, {"confirm_delete": "yes"})
        self.assert_target_preserved()

    def test_untrusted_project_name_is_escaped(self):
        payload = '<img src=x onerror="window.__tf_xss_probe=1">'
        Project.objects.filter(pk=self.project.pk).update(name=payload)
        response = self.client.get(self.url)
        self.assertContains(response, escape(payload))
        self.assertNotContains(response, payload)
