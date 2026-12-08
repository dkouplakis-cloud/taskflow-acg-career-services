"""XSS regression tests: untrusted text remains data, not executable markup."""

from html.parser import HTMLParser
from io import BytesIO
from urllib.parse import urlsplit

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape
from PIL import Image

from catalog.forms import CatalogItemForm
from catalog.models import Category, CatalogItem
from core.models import StudentRegistrationRequest, UserProfile
from core.profile_forms import AvatarUploadForm
from projects.models import Project
from tasks.models import Task


MARKER = "__tf_xss_probe"
PAYLOAD = '"><img src=x onerror="window.__tf_xss_probe=1">'
SCRIPT_PAYLOAD = '<script>window.__tf_xss_probe=1</script>'
TEXTAREA_PAYLOAD = '</textarea><img src=x onerror="window.__tf_xss_probe=1">'


class ProbeParser(HTMLParser):
    """Detect probe-controlled active elements/attributes, not escaped text."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.unsafe = []
        self.inputs = []
        self.in_script = False

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "input":
            self.inputs.append(attributes)
        if tag == "script":
            self.in_script = True
        for key, value in attrs:
            if value and MARKER in value:
                if key.startswith("on") or key in {"srcdoc", "style"}:
                    self.unsafe.append((tag, key))
                if key in {"href", "src", "action", "formaction", "xlink:href"}:
                    if urlsplit(value).scheme.lower() in {"javascript", "data", "vbscript"}:
                        self.unsafe.append((tag, key))

    def handle_endtag(self, tag):
        if tag == "script":
            self.in_script = False

    def handle_data(self, data):
        if self.in_script and MARKER in data:
            self.unsafe.append(("script", "body"))


class XssSecurityTests(TestCase):
    PASSWORD = "X7!bR4#tK9@wL2$z"

    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.student = user_model.objects.create_user(
            username="xss_student_test", password=cls.PASSWORD,
            first_name="Test", last_name="Student", email="xss-student@example.com",
        )
        cls.admin = user_model.objects.create_user(username="xss_admin_test")
        profile = cls.admin.profile
        profile.role = UserProfile.Role.ADMIN
        profile.save()
        cls.staff = user_model.objects.create_user(username="xss_staff_test")
        group, _ = Group.objects.get_or_create(name="Career Services Staff")
        cls.staff.groups.add(group)
        cls.category = Category.objects.create(name=PAYLOAD, slug="xss-test-category")
        cls.item = CatalogItem.objects.create(
            name=PAYLOAD, slug="xss-test-item", category=cls.category,
            description=SCRIPT_PAYLOAD, target_audience=PAYLOAD,
            image="catalog/items/xss-test.png", is_active=True, is_available=True,
        )
        cls.project = Project.objects.create(owner=cls.staff, name=PAYLOAD,
                                             description=SCRIPT_PAYLOAD)
        cls.task = Task.objects.create(project=cls.project, name=PAYLOAD,
                                       description=SCRIPT_PAYLOAD, due_date=timezone.localdate())

    def assert_probe_escaped(self, response, payload):
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, str(escape(payload)))
        self.assertNotContains(response, payload)
        parser = ProbeParser()
        parser.feed(response.content.decode(response.charset))
        parser.close()
        self.assertEqual(parser.unsafe, [])
        return parser

    def test_reflected_catalogue_search(self):
        for payload in (PAYLOAD, SCRIPT_PAYLOAD, TEXTAREA_PAYLOAD):
            with self.subTest(payload=payload):
                response = self.client.get(reverse("catalog:list"), {"q": payload})
                parser = self.assert_probe_escaped(response, payload)
                self.assertTrue(any(a.get("name") == "q" and a.get("value") == payload
                                    for a in parser.inputs))

    def test_stored_catalogue_text(self):
        for url in (reverse("catalog:list"), reverse("catalog:detail", args=[self.item.slug])):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assert_probe_escaped(response, PAYLOAD)
                self.assert_probe_escaped(response, SCRIPT_PAYLOAD)

    def test_stored_catalogue_administration(self):
        self.client.force_login(self.admin)
        for name in ("category_list", "item_list"):
            with self.subTest(name=name):
                response = self.client.get(reverse("catalog_management:" + name))
                self.assert_probe_escaped(response, PAYLOAD)

    def test_analytics_html_and_json(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("catalog_management:analytics"))
        self.assert_probe_escaped(response, PAYLOAD)
        response = self.client.get(reverse("catalog_management:analytics_data"))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.headers["Content-Type"].startswith("application/json"))
        rows = response.json()["catalogue"]["category_distribution"]
        self.assertTrue(any(row["label"] == PAYLOAD for row in rows))

    def registration_data(self):
        return {"username": "xss_pending_test", "first_name": PAYLOAD,
                "last_name": "Student", "email": "xss-pending@example.com",
                "password1": self.PASSWORD, "password2": self.PASSWORD}

    def test_invalid_registration_reflects_escaped_name(self):
        data = self.registration_data()
        data["email"] = "invalid-email"
        response = self.client.post(reverse("student_register"), data)
        self.assert_probe_escaped(response, PAYLOAD)
        self.assertFalse(StudentRegistrationRequest.objects.filter(username=data["username"]).exists())

    def test_stored_registration_name_in_review(self):
        data = self.registration_data()
        response = self.client.post(reverse("student_register"), data)
        self.assertEqual(response.status_code, 302)
        application = StudentRegistrationRequest.objects.get(username=data["username"])
        self.assertEqual(application.first_name, PAYLOAD)
        self.assertEqual(application.status, StudentRegistrationRequest.Status.PENDING)
        self.client.force_login(self.admin)
        response = self.client.get(reverse("registration_management:request_detail", args=[application.pk]))
        self.assert_probe_escaped(response, PAYLOAD)

    def test_stored_profile_name_and_biography(self):
        self.client.force_login(self.student)
        response = self.client.post(reverse("profile:edit"), {
            "action": "details", "first_name": PAYLOAD, "last_name": "Student",
            "bio": TEXTAREA_PAYLOAD,
        })
        self.assertEqual(response.status_code, 302)
        self.student.refresh_from_db()
        self.assertEqual(self.student.first_name, PAYLOAD)
        self.assertEqual(UserProfile.objects.get(user=self.student).bio, TEXTAREA_PAYLOAD)
        for name in ("detail", "edit"):
            with self.subTest(name=name):
                response = self.client.get(reverse("profile:" + name))
                self.assert_probe_escaped(response, PAYLOAD)
                self.assert_probe_escaped(response, TEXTAREA_PAYLOAD)

    def test_stored_project_and_task_views(self):
        self.client.force_login(self.staff)
        url = reverse("projects:project_detail", args=[self.project.pk])
        for view in ("list", "board", "calendar"):
            with self.subTest(view=view):
                response = self.client.get(url, {"view": view})
                self.assert_probe_escaped(response, PAYLOAD)
                self.assert_probe_escaped(response, SCRIPT_PAYLOAD)
        self.assert_probe_escaped(self.client.get(reverse("projects:project_list")), PAYLOAD)

    def test_task_filter_html_fragment_is_escaped(self):
        self.client.force_login(self.staff)
        response = self.client.get(reverse("projects:project_detail", args=[self.project.pk]),
                                   {"q": PAYLOAD}, HTTP_X_REQUESTED_WITH="XMLHttpRequest",
                                   HTTP_ACCEPT="text/html")
        parser = self.assert_probe_escaped(response, PAYLOAD)
        self.assertContains(response, 'id="tf-task-results"')
        self.assertTrue(any(a.get("name") == "q" and a.get("value") == PAYLOAD
                            for a in parser.inputs))
        self.assertIn(self.task.pk, [task.pk for task in response.context["visible_tasks"]])

    def test_login_rejects_executable_redirect_schemes(self):
        for target in ("javascript:window.__tf_xss_probe=1", "data:text/html," + SCRIPT_PAYLOAD):
            with self.subTest(target=target):
                self.client.logout()
                response = self.client.post(reverse("login"), {
                    "username": self.student.username, "password": self.PASSWORD, "next": target,
                })
                self.assertRedirects(response, reverse("profile:dashboard"), fetch_redirect_response=False)

    def image_form(self, filename, content, mime="image/png"):
        return CatalogItemForm(data={"name": "Upload probe", "description": "Test image",
            "category": self.category.pk, "price": "0.00", "delivery_format": "in_person",
            "is_active": True, "is_available": True},
            files={"image": SimpleUploadedFile(filename, content, content_type=mime)})

    @staticmethod
    def png_bytes():
        with BytesIO() as buffer:
            Image.new("RGB", (8, 8), "blue").save(buffer, format="PNG")
            return buffer.getvalue()

    def test_catalogue_rejects_html_disguised_as_png(self):
        form = self.image_form("test.png", SCRIPT_PAYLOAD.encode())
        self.assertFalse(form.is_valid())
        self.assertIn("image", form.errors)

    def test_catalogue_rejects_mismatched_image_extension(self):
        for filename in ("test.jpg", "test.webp", "test.gif"):
            with self.subTest(filename=filename):
                form = self.image_form(filename, self.png_bytes())
                self.assertFalse(form.is_valid())
                self.assertIn("image", form.errors)

    def test_catalogue_accepts_matching_png(self):
        form = self.image_form("test.png", self.png_bytes())
        self.assertTrue(form.is_valid(), form.errors)

    def test_avatar_normalization_discards_appended_html(self):
        content = self.png_bytes() + SCRIPT_PAYLOAD.encode()
        form = AvatarUploadForm(data={}, files={"avatar": SimpleUploadedFile(
            "test.png", content, content_type="image/png")})
        self.assertTrue(form.is_valid(), form.errors)
        normalized = form.cleaned_data["avatar"]
        normalized.seek(0)
        self.assertNotIn(MARKER.encode(), normalized.read())
