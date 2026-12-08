"""
Views for displaying and managing user projects.

Project information is accessible only to
authenticated users with appropriate ownership.
"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, render, redirect
from django.views.decorators.http import require_http_methods
from django.views.decorators.csrf import csrf_protect
from core.models import TeamMember
from django.db.models import Count, Q
from django.utils import timezone
from tasks.models import Task
from collections import defaultdict
from .forms import ProjectForm
from .models import Project
from calendar import Calendar
from .transactions import workspace_write_transaction
from core.permissions import (
    career_services_staff_required,
    is_career_services_staff,
    workspace_required,
)
from datetime import date
from .permissions import (
    can_modify_project_tasks,
    visible_projects_for_user,
)
from .calendar_services import build_calendar_context
from django.http import HttpResponseBadRequest


@workspace_required
def project_list(request):
    """
    Display projects according to Career Services permissions.

    Career Services staff can view every internal project.
    Other workspace members require explicit project-level
    authorization.
    """

    # Apply centralized project-level visibility rules.
    projects = visible_projects_for_user(request.user)

    # Determine whether the authenticated workspace member
    # has authority to create and manage projects.
    can_manage_projects = is_career_services_staff(
        request.user
    )

    # Pass authorized projects and management permissions
    # to the template for permission-aware rendering.
    context = {
        "projects": projects,
        "can_manage_projects": can_manage_projects,
    }

    return render(
        request,
        "projects/project_list.html",
        context
    )


@career_services_staff_required
@require_http_methods(["GET", "POST"])
@workspace_write_transaction(staff_only=True)
def project_create(request):
    """
    Allow an authenticated user to create a project.

    GET displays an empty form.
    POST validates and saves the submitted information.
    """

    if request.method == 'POST':
        form = ProjectForm(request.POST)
        
        if form.is_valid():

            # Assign project ownership on the server.
            project = form.save(commit=False)
            project.owner = request.user
            project.save()

            # Persist the selected collaborators within
            # the protected workspace transaction.
            form.save_m2m()

            # Confirm successful creation.
            messages.success(
                request,
                'Your project was created successfully.'
            )

            return redirect('projects:project_list')

    else:
        # Display an empty form for a new project.
        form = ProjectForm()

    # Reuse this template for creation and future editing.
    context = {
        'form': form,
        'page_title': 'Create a Project',
        'submit_label': 'Create Project',
    }

    return render(
        request,
        'projects/project_form.html',
        context
    )

@workspace_required
@require_http_methods(["GET"])
def project_detail(request, project_id):
    """
    Display a project and its associated tasks.

    Career Services staff may view all internal projects.
    Authorized faculty and student assistants may view
    only projects with explicit access grants.
    """

    # Restrict the lookup to projects the user may view.
    # Prefetch tasks to preserve efficient database access.
    project = get_object_or_404(
        visible_projects_for_user(
            request.user
        ).prefetch_related("tasks"),
        pk=project_id
    )

    
    # Retrieve the project's tasks.
    tasks = list(project.tasks.all())

    # Calculate task statistics dynamically.
    total_tasks = len(tasks)

    pending_tasks = sum(
        task.status == "pending"
        for task in tasks
    )

    in_progress_tasks = sum(
        task.status == "in_progress"
        for task in tasks
    )

    completed_tasks = sum(
        task.status == "completed"
        for task in tasks
    )

    # Calculate the overall completion percentage.
    completion_percentage = (
        round((completed_tasks / total_tasks) * 100)
        if total_tasks > 0
        else 0
    )

    task_stats = {
        "total": total_tasks,
        "pending": pending_tasks,
        "in_progress": in_progress_tasks,
        "completed": completed_tasks,
        "completion_percentage": completion_percentage,
    }
    

    # ==========================================
    # TASK SEARCH, FILTERING AND SORTING
    # ==========================================

    # Read and safely normalize URL parameters.
    search_query = request.GET.get("q", "").strip()[:200]
    status_filter = request.GET.get("status", "")
    priority_filter = request.GET.get("priority", "")
    sort_order = request.GET.get("sort", "due_soon")

    # Start with tasks belonging to this project.
    # Project ownership is already verified above.
    visible_tasks = project.tasks.select_related(
        "assignee"
    ).all()

    # Search task names and descriptions.
    if search_query:
        visible_tasks = visible_tasks.filter(
            Q(name__icontains=search_query)
            | Q(description__icontains=search_query)
        )

    # Filter by task status.
    allowed_statuses = (
        "pending",
        "in_progress",
        "completed",
    )

    if status_filter in allowed_statuses:
        visible_tasks = visible_tasks.filter(
            status=status_filter
        )

    # Filter by priority.
    allowed_priorities = (
        "low",
        "medium",
        "high",
    )

    if priority_filter in allowed_priorities:
        visible_tasks = visible_tasks.filter(
            priority=priority_filter
        )

    # Use an allowlist for safe database sorting.
    sort_options = {
        "due_soon": ("due_date", "pk"),
        "due_late": ("-due_date", "-pk"),
        "name_az": ("name", "pk"),
        "name_za": ("-name", "-pk"),
    }

    if sort_order not in sort_options:
        sort_order = "due_soon"

    visible_tasks = visible_tasks.order_by(
        *sort_options[sort_order]
    )

    # Select a supported workspace presentation.
    # Unknown or manipulated values safely return to List.
    workspace_view = request.GET.get("view", "list")

    if workspace_view not in ("list", "board", "calendar"):
        workspace_view = "list"

    # Evaluate the filtered queryset once so that every
    # workspace presentation uses the same task records.
    visible_tasks = list(visible_tasks)

    visible_task_count = len(visible_tasks)

    # Group filtered tasks by their persistent database status.
    # Preserve the selected task sorting within each column.
    board_columns = [
        {
            "status": status,
            "label": label,
            "tasks": [
                task
                for task in visible_tasks
                if task.status == status
            ],
        }
        for status, label in Task.Status.choices
    ]

    # Retain the selected filters in the interface.
    task_filters = {
        "q": search_query,
        "status": status_filter,
        "priority": priority_filter,
        "sort": sort_order,
    }

    context = {
        "project": project,
        "tasks": tasks,
        "task_stats": task_stats,
        "visible_tasks": visible_tasks,
        "visible_task_count": visible_task_count,
        "task_filters": task_filters,
        "workspace_view": workspace_view,
        "board_columns": board_columns,

        # Project management remains restricted to
        # authorized Career Services staff.
        "can_manage_project": is_career_services_staff(
            request.user
        ),

        # Task management is available to staff and
        # explicitly authorized project contributors.
        "can_modify_tasks": can_modify_project_tasks(
            request.user,
            project
        ),
    }

    # Generate a project-specific calendar using the same
    # authorized and filtered tasks as List and Board.
    if workspace_view == "calendar":

        calendar_context = build_calendar_context(
            tasks=visible_tasks,
            requested_month=request.GET.get("month", ""),
        )

        context.update(calendar_context)

    return render(
        request,
        "projects/project_detail.html",
        context
    )

"""
Allow authorized Career Services staff to edit a project.

GET displays the existing project information.
POST validates and saves the updated information.

Staff access is organization-wide, regardless of ownership.
"""

@career_services_staff_required
@require_http_methods(["GET", "POST"])
@workspace_write_transaction(staff_only=True)
def project_update(request, project_id):
    """
    Allow the owner to edit an existing project.

    GET displays the current project information.
    POST validates and saves the updated information.
    """

    # Staff authorization is enforced by the view decorator.
    # Authorized Career Services staff may manage any project
    project = get_object_or_404(
        Project,
        pk=project_id,
    )

    if request.method == "POST":
        form = ProjectForm(
            request.POST,
            instance=project
        )

        if form.is_valid():

            # Persist project fields and collaborators
            # within the protected workspace transaction.
            form.save()

            messages.success(
                request,
                "Your project was updated successfully."
            )

            return redirect(
                "projects:project_detail",
                project_id=project.pk
            )

    else:
        # Prepopulate the form with existing project data.
        form = ProjectForm(instance=project)

    context = {
        "form": form,
        "project": project,
        "page_title": "Edit Project",
        "submit_label": "Save Changes",
    }

    return render(
        request,
        "projects/project_form.html",
        context
    )

@career_services_staff_required
@require_http_methods(["GET", "POST"])
@csrf_protect
@workspace_write_transaction(staff_only=True)
def project_delete(request, project_id):
    """Confirm on GET; permanently delete only on an authorized POST."""
    project = get_object_or_404(Project, pk=project_id)

    if request.method == "POST":
        if request.POST.getlist("confirm_delete") == ["yes"]:
            project_name = project.name
            # The existing workspace transaction serializes this cascade
            # with task creation, assignment and access changes.
            project.delete()
            messages.success(
                request, f'Project "{project_name}" was deleted successfully.'
            )
            return redirect("projects:project_list")
        confirmation_error = "Please confirm permanent deletion."
    else:
        confirmation_error = ""

    return render(
        request,
        "projects/project_confirm_delete.html",
        {
            "project": project,
            "task_count": project.tasks.count(),
            "access_count": project.access_grants.count(),
            "confirmation_error": confirmation_error,
        },
        status=400 if confirmation_error else 200,
    )


@workspace_required
def analytics_dashboard(request):

    """
    Display task analytics for projects owned
    by the currently authenticated user.

    Supports filtering by a specific project.
    """

    # Restrict analytics to projects visible to this user.
    # Staff see all projects; scoped members see granted projects.
    projects = visible_projects_for_user(
        request.user
    ).order_by("name")

    # Initially display analytics for all projects.
    selected_project = None

    # Validate the optional project identifier before
    # passing untrusted input to the database lookup.
    project_values = request.GET.getlist("project")

    # Reject ambiguous submissions rather than silently
    # selecting one of several supplied identifiers.
    if len(project_values) > 1:
        return HttpResponseBadRequest(
            "Select a single valid project.",
            content_type="text/plain; charset=utf-8",
        )

    project_id = (
        project_values[0] if project_values else ""
    )

    if project_id:

        # Bound the input before integer conversion.
        # Accept only canonical positive ASCII integers.
        if (
            len(project_id) > 19
            or not project_id.isascii()
            or not project_id.isdecimal()
            or project_id.startswith("0")
        ):
            return HttpResponseBadRequest(
                "Select a valid project.",
                content_type="text/plain; charset=utf-8",
            )

        project_pk = int(project_id)

        # Respect the signed 64-bit identifier range.
        if project_pk > 9223372036854775807:
            return HttpResponseBadRequest(
                "Select a valid project.",
                content_type="text/plain; charset=utf-8",
            )

        # Preserve object-level authorization by retrieving
        # the project exclusively from the visible queryset.
        selected_project = get_object_or_404(
            projects,
            pk=project_pk
        )

    # Include tasks only from projects visible to this user.
    # This prevents cross-project analytics data exposure.
    tasks = Task.objects.filter(
        project__in=projects
    )

    # Filter tasks if a project was selected.
    if selected_project is not None:
        tasks = tasks.filter(
            project=selected_project
        )

    # Calculate task status and priority statistics.
    statistics = tasks.aggregate(
        total=Count("id"),

        pending=Count(
            "id",
            filter=Q(status="pending")
        ),

        in_progress=Count(
            "id",
            filter=Q(status="in_progress")
        ),

        completed=Count(
            "id",
            filter=Q(status="completed")
        ),

        high_priority=Count(
            "id",
            filter=Q(priority="high")
        ),

        medium_priority=Count(
            "id",
            filter=Q(priority="medium")
        ),

        low_priority=Count(
            "id",
            filter=Q(priority="low")
        ),

        overdue=Count(
            "id",
            filter=(
                Q(due_date__lt=timezone.localdate())
                & ~Q(status="completed")
            )
        )
    )

    total_tasks = statistics["total"]
    completed_tasks = statistics["completed"]

    # Safely calculate completion rate.
    completion_rate = (
        round(completed_tasks / total_tasks * 100)
        if total_tasks > 0
        else 0
    )

    # Calculate workload using only authorized projects.
    # Staff see office-wide workload; scoped members see
    # assignments belonging to their granted projects.
    workload_filter = Q(
        assigned_tasks__project__in=projects
    )

    # Respect the selected project filter.
    if selected_project is not None:
        workload_filter &= Q(
            assigned_tasks__project=selected_project
        )

    # Start with the active Career Services team.
    team_members = TeamMember.objects.filter(
        is_active=True
    )

    # Scoped workspace members see only team members
    # associated with projects they are authorized to view.
    # Career Services staff retain the full active directory.
    if not is_career_services_staff(request.user):
        visible_member_ids = set(
            projects.values_list("project_manager_id", flat=True)
        )

        # Include collaborators from authorized projects.
        visible_member_ids.update(
            projects.values_list("collaborators__pk", flat=True)
        )

        # Include existing task assignees, even if they
        # are no longer project collaborators.
        visible_member_ids.update(
            tasks.values_list("assignee_id", flat=True)
        )

        # Exclude missing manager, collaborator or assignee IDs.
        visible_member_ids.discard(None)

        team_members = team_members.filter(
            pk__in=visible_member_ids
        )

    # When filtering by project, show its manager,
    # collaborators and any existing task assignees.
    if selected_project is not None:

        member_ids = set(
            selected_project.collaborators.values_list(
                "pk",
                flat=True
            )
        )

        if selected_project.project_manager_id:
            member_ids.add(
                selected_project.project_manager_id
            )

        # Keep previously assigned members visible,
        # even if the project team later changes.
        member_ids.update(
            Task.objects.filter(
                project=selected_project,
                assignee__isnull=False
            ).values_list(
                "assignee_id",
                flat=True
            )
        )

        team_members = team_members.filter(
            pk__in=member_ids
        )

    team_workload = team_members.annotate(

        assigned_total=Count(
            "assigned_tasks",
            filter=workload_filter,
            distinct=True
        ),
        assigned_completed=Count(
            "assigned_tasks",
            filter=(
                workload_filter
                & Q(assigned_tasks__status="completed")
            ),
            distinct=True
        )
    ).order_by("full_name")


    # Prepare task lists for the expandable team cards.
    # The existing tasks queryset is already restricted
    # to projects owned by the authenticated user
    # and respects the selected project filter.

    assigned_task_map = defaultdict(list)
    overseen_task_map = defaultdict(list)

    # Cache modification permissions per project to avoid
    # repeating authorization queries for every task.
    project_task_permissions = {}

    visible_tasks = tasks.select_related(
        "project",
        "assignee"
    ).order_by("due_date", "pk")

    for task in visible_tasks:

        # A scoped workspace member may have different
        # access levels across different projects.
        if task.project_id not in project_task_permissions:

            project_task_permissions[task.project_id] = (
                can_modify_project_tasks(
                    request.user,
                    task.project
                )
            )

        # Presentation-only permission flag.
        # Actual task endpoints independently enforce access.
        task.can_modify = project_task_permissions[
            task.project_id
        ]

        # Tasks assigned directly to a team member.
        if task.assignee_id:
            assigned_task_map[
                task.assignee_id
            ].append(task)

        # Tasks overseen by the project manager.
        if task.project.project_manager_id:
            overseen_task_map[
                task.project.project_manager_id
            ].append(task)

    # Calculate each team member's completion percentage.
    # These values are calculated for display only.
    
    for member in team_workload:

        # Tasks directly assigned to this member.
        member.assigned_task_list = (
            assigned_task_map.get(member.pk, [])
        )

        # Tasks belonging to projects managed by
        # this member, even when assigned to others.
        member.overseen_task_list = (
            overseen_task_map.get(member.pk, [])
        )

        member.overseen_task_count = len(
            member.overseen_task_list
        )

        # Direct-assignment completion rate.
        member.completion_rate = (
            round(
                member.assigned_completed
                / member.assigned_total
                * 100
            )
            if member.assigned_total > 0
            else 0
        )

    context = {
        "projects": projects,
        "selected_project": selected_project,
        "total_projects": projects.count(),
        "statistics": statistics,
        "completion_rate": completion_rate,
        "team_workload": team_workload,
    }

    return render(
        request,
        "projects/analytics.html",
        context
    )


@workspace_required
def schedule_dashboard(request):
    """
    Display scheduled tasks from projects accessible
    to the authenticated Career Services workspace member.

    Staff see office-wide tasks, while authorized faculty
    and student assistants see only granted projects.
    """

    # Apply centralized project visibility permissions.
    projects = visible_projects_for_user(request.user)

    # Retrieve tasks exclusively from authorized projects.
    scheduled_tasks = (
        Task.objects.filter(project__in=projects)
        .select_related("project", "assignee")
        .order_by("due_date", "pk")
    )

    # Reuse the shared calendar generation service.
    context = build_calendar_context(
        tasks=scheduled_tasks,
        requested_month=request.GET.get("month", ""),
    )

    # Preserve the existing Schedule template context.
    context["scheduled_tasks"] = scheduled_tasks

    return render(
        request,
        "projects/schedule.html",
        context,
    )