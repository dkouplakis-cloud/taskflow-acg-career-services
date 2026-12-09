# TaskFlow | ACG Career Services

TaskFlow is a full-stack academic web application developed
to support the operational activities of the ACG Career
Services Office and the career development needs of students.

## Project information

- Course: ITC4214 - Internet Programming
- Assessment: Individual Final Coursework
- Organization: ACG Career Services Office
- Architecture: Full-stack Django web application
- Status: Academic demonstration; production acceptance is verified separately

## Application architecture

TaskFlow provides two complementary application areas:

### Student-facing services

- Public Career Services catalogue, About and Contact pages.
- Catalogue categories, subcategories and service images.
- Catalogue search, filtering and service details.
- Administrator-approved student registration.
- Authentication and personal profile management.
- Personalized dashboard and activity history.
- Shopping cart, checkout and order history.
- Simulated payments and delivery progress.
- Asynchronous service ratings and personalized recommendations.
- Account password changes and personal activity tracking.

### Internal Career Services workspace

- Role-aware access to authorized workspace members.
- Project and task management, including confirmed project deletion.
- Project list, board and calendar interfaces.
- Task assignment and progress monitoring.
- Schedule and workspace analytics.
- Administrative catalogue and category management.
- User management and registration approval.
- Order management and business analytics.
- Custom administration gateway with protected management routes.

### Authorization model

Application roles (Administrator, Power User and Regular User) are
independent of native Django staff/superuser flags and workspace
group membership. Application administrators manage the catalogue,
accounts, registrations, orders and business analytics. Career Services
Staff have office-wide workspace access. Authorized Faculty and Career
Services Student Assistants require explicit project access grants;
Contributor access permits task operations within the assigned project.
Ordinary students cannot access internal workspace or administration
URLs. Students cannot grant themselves privileged roles.

Recommendations use recent distinct catalogue views and positive
ratings to identify relevant categories, with community and newest-item
fallbacks. Business analytics use database aggregation and protected JSON
endpoints to support interactive charts and filters.

## Technology stack

- Python 3.13 (local verification: 3.13.17)
- Django 5.2.20 (see `requirements.txt` for exact dependency versions)
- SQLite
- HTML5 and Django templates
- CSS3 and Bootstrap 5
- JavaScript
- Chart.js
- Git and GitHub

## Repository structure

```text
config/       Django configuration and entry points
core/         Shared pages, accounts and access control
catalog/      Catalogue, checkout, orders and analytics
projects/     Project management and workspace analytics
tasks/        Task management
templates/    Django templates and reusable components
assets/       Static stylesheets, scripts and images
tools/        Development utilities
manage.py     Django management entry point
```

## Local development

Clone the repository and select the final-django branch:

```bash
git clone https://github.com/dkouplakis-cloud/taskflow-acg-career-services.git
cd taskflow-acg-career-services
git checkout final-django
python -m venv .venv
```

Activate the virtual environment.

Windows PowerShell:

```powershell
.\.venv\Scripts\Activate.ps1
```

Linux or macOS:

```bash
source .venv/bin/activate
```

Install the pinned dependencies:

```bash
python -m pip install -r requirements.txt
```

Review `.env.example` and create a local `.env` file. Generate a
unique development secret locally:

```bash
python -c "import secrets; print(secrets.token_urlsafe(64))"
```

Set `DJANGO_SECRET_KEY` in `.env` to the generated value instead of
the example placeholder. Do not share the value or commit `.env`.
Use `config.settings` for local development; do not reuse a production
secret or production environment configuration.

Initialize the local database and start the development server:

```bash
python manage.py migrate
python manage.py check
python manage.py runserver
```

The development server is intended for local use only.

### Initial accounts and demonstration data

Migrations initialize the schema and seed workspace groups and team
records; they do not recreate the populated demonstration database,
private demo accounts or uploaded catalogue images. For an authorized
copy of the prepared demonstration environment, restore the matching
verified SQLite and media backups before starting the server. Keep
these backups and their credentials private.

For a fresh local database only, create an initial trusted administrator
with `python manage.py createsuperuser --username local_admin`. Django
creates a Regular User application profile by default. Before first
login, a trusted local operator must bootstrap the application role
and workspace membership using `python manage.py shell`:

```python
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import transaction
from core.models import UserProfile

with transaction.atomic():
    admin = get_user_model().objects.get(username="local_admin")
    assert admin.is_active and admin.is_superuser and admin.is_staff
    assert not UserProfile.objects.filter(role=UserProfile.Role.ADMIN).exists()
    admin.profile.role = UserProfile.Role.ADMIN
    admin.profile.save(update_fields=["role", "updated_at"])
    admin.groups.add(Group.objects.get(name="Career Services Staff"))
```

Do not use this one-time bootstrap on an existing demonstration or
production database. Use the protected TaskFlow administration interface
for subsequent account management. Populate a fresh catalogue through
the custom management screens, including categories and item images.
The `seed_catalogue` command is an incremental importer, not a clean
database initializer: it requires the original root categories, existing
CV Writing Workshop with its image, and all required seed images. Use
`python manage.py seed_catalogue --dry-run` before `--apply` only when
those prerequisites are satisfied.

The prepared local demonstration contains three root categories, nine
subcategories, 20 public items with images and all three required
application roles. Demo credentials are delivered separately to the
assessor, never in the public repository.

## Automated testing

Run the complete application regression suite:

```bash
python manage.py test
```

The regression suite covers authorization, account lifecycle, input
validation, SQL injection, CSRF, XSS, transactional checkout, analytics,
error handlers and responsive interface contracts. Browser and hosted
acceptance are separate from automated test results.

Check migration consistency:

```bash
python manage.py makemigrations --check --dry-run
python manage.py migrate --plan
```

## Security and privacy

The application implements framework-native authentication,
CSRF protection, role-based and object-level authorization,
input validation, escaping, session revocation and transaction-aware
business operations. Both custom 404 and 500 responses are designed
to avoid exposing internal exception or request details. Public Contact
submissions retain CSRF protection and validation; this is not a
substitute for anti-spam controls.

Payment processing is simulated for academic demonstration.
Real payment credentials must not be entered.

The production configuration is provided separately through
`config.production`. Production secrets must be supplied
through the deployment environment.

## Production deployment

Use the free PythonAnywhere EU deployment prepared for this coursework,
with the verified Python runtime and the pinned dependencies. Do not use
Django's development server as a production server. The following
procedure assumes the hosting environment and private storage have been
prepared; it does not provision them automatically.

1. Deploy the approved `final-django` commit into the hosting checkout.
   Create or activate the hosting virtual environment and install
   `requirements.txt`; run `python -m pip check`.
2. Supply `DJANGO_SETTINGS_MODULE=config.production`, a unique strong
   `DJANGO_SECRET_KEY` (at least 50 characters, no whitespace), and
   `DJANGO_ALLOWED_HOSTS` (explicit comma-separated hostnames, without
   schemes, ports or wildcards) in the private hosting environment.
   Production settings deliberately do not load the development `.env`.
   Keep private configuration outside the public source tree. Ensure
   both the WSGI process and administrative shell commands receive the
   required variables; a WSGI-only loader does not configure the shell.
3. Restore the authorized, matching SQLite and uploaded media backups
   into the configured persistent locations (`db.sqlite3` and `media/`
   under the checkout). Back up existing hosted data before replacing it.
   Do not copy a running SQLite database directly.
4. From the prepared hosting shell, with production variables loaded:

   ```bash
   python manage.py migrate --plan --settings=config.production
   python manage.py migrate --settings=config.production
   python manage.py collectstatic --noinput --settings=config.production
   python manage.py check --deploy --settings=config.production
   ```

5. Configure the host's WSGI application to load the private production
   environment before importing `config.wsgi.application`. Map `/static/`
   to `staticfiles/`; verify appropriate serving of public catalogue
   media from `media/` without exposing secrets, backups or unrelated
   private files. Restrict mappings to the intended directories.
6. Verify the hosting proxy's HTTPS signalling before trusting any
   forwarded header. `SECURE_SSL_REDIRECT` and secure cookies are
   enabled by default. After successful live HTTPS verification, the
   initial HSTS policy is host-only with a one-hour max-age (3600 seconds).
   Subdomain coverage and preload remain disabled. The proxy setting
   remains `SECURE_PROXY_SSL_HEADER=None`; do not trust forwarded headers
   blindly. Verify the live HSTS header after reload. Do not suppress
   deployment warnings; document the intentional HSTS scope.
7. Reload the hosted application and verify valid HTTPS, redirect
   behaviour, cookie security, custom 404/500 handling, static assets,
   public catalogue images, role restrictions and the three demo logins.
   Use controlled tests for server errors, not a public crash endpoint.
   Record the final deployment check output and Lighthouse Performance,
   Accessibility, Best Practices and SEO scores for the assessment.

The deployed URL, demo credentials and unlisted demonstration video URL
are supplied separately for assessment. No live deployment result is
implied by these instructions.

## Backup and recovery

Database and uploaded media backups are maintained separately
from the source repository.

Backup verification includes SHA-256 checksums, Git bundle verification,
SQLite integrity and foreign-key checks, media archive validation and
isolated recovery. Keep the matching source commit, database and media
together. Test restoration in a separate directory before replacing
working data. Do not include production secrets in public backups.

Do not publish private databases, personal information,
production secrets or confidential backup archives.

## Development history

The original standalone frontend implementation has been
superseded by the Django application.

Its historical source remains available through Git history,
including commit `f5dfbbf`. The `final-django` branch is the release branch for the full-stack
application; development and optimization commits are retained in Git
history.

## Academic disclaimer

TaskFlow is an individual academic coursework project developed
for ITC4214 Internet Programming at The American College of Greece.

It uses ACG Career Services as its organizational context but
is not an officially deployed or endorsed institutional service.
