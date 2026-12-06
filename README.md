# TaskFlow | ACG Career Services

TaskFlow is a full-stack academic web application developed
to support the operational activities of the ACG Career
Services Office and the career development needs of students.

## Project information

- Course: ITC4214 - Internet Programming
- Assessment: Individual Final Coursework
- Organization: ACG Career Services Office
- Architecture: Full-stack Django web application
- Status: Academic demonstration under development

## Application architecture

TaskFlow provides two complementary application areas:

### Student-facing services

- Career Services catalogue with categories and subcategories.
- Catalogue search, filtering and service details.
- Administrator-approved student registration.
- Authentication and personal profile management.
- Personalized dashboard and activity history.
- Shopping cart, checkout and order history.
- Simulated payments and delivery progress.
- Service ratings and personalized recommendations.

### Internal Career Services workspace

- Role-aware access to authorized workspace members.
- Project and task management.
- Project list, board and calendar interfaces.
- Task assignment and progress monitoring.
- Schedule and workspace analytics.
- Administrative catalogue and category management.
- User management and registration approval.
- Order management and business analytics.

## Technology stack

- Python 3.13
- Django 5.2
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

Review `.env.example` and create a local `.env` file
with appropriate development configuration and a unique
development secret key. Never commit actual secrets.

Initialize the local database and start the development server:

```bash
python manage.py migrate
python manage.py check
python manage.py runserver
```

The development server is intended for local use only.

## Automated testing

Run the complete application regression suite:

```bash
python manage.py test
```

Check migration consistency:

```bash
python manage.py makemigrations --check --dry-run
python manage.py migrate --plan
```

## Security and privacy

The application implements framework-native authentication,
CSRF protection, role-based and object-level authorization,
input validation and transaction-aware business operations.

Payment processing is simulated for academic demonstration.
Real payment credentials must not be entered.

The production configuration is provided separately through
`config.production`. Production secrets must be supplied
through the deployment environment.

Public HTTPS deployment and live production acceptance
remain pending at this development checkpoint.

## Backup and recovery

Database and uploaded media backups are maintained separately
from the source repository.

Backup verification includes SHA-256 checksums, database
integrity checks and isolated storage recovery.

Do not publish private databases, personal information,
production secrets or confidential backup archives.

## Development history

The original standalone frontend implementation has been
superseded by the Django application.

Its historical source remains available through Git history,
including commit `f5dfbbf`. The final-django branch contains
the current full-stack implementation.

## Academic disclaimer

TaskFlow is an individual academic coursework project developed
for ITC4214 Internet Programming at The American College of Greece.

It uses ACG Career Services as its organizational context but
is not an officially deployed or endorsed institutional service.
