
"""
TaskFlow | ACG Career Services

Shared calendar generation for the workspace Schedule
and individual project Calendar views.

Callers must supply authorized task records.
"""

from calendar import Calendar
from datetime import date

from django.utils import timezone


def build_calendar_context(tasks, requested_month=""):
    """
    Build a Monday-first monthly calendar using
    previously authorized task records.
    """

    today = timezone.localdate()

    displayed_month = today.replace(day=1)

    # Validate the requested calendar month.
    # Invalid values fall back to the current month.
    if requested_month:

        try:

            if (
                len(requested_month) != 7
                or requested_month[4] != "-"
            ):
                raise ValueError("Invalid month format.")

            displayed_month = date.fromisoformat(
                f"{requested_month}-01"
            )

        except ValueError:

            displayed_month = today.replace(day=1)

    calendar = Calendar(firstweekday=0)

    # Generate complete Monday-first calendar weeks.
    try:

        calendar_weeks = calendar.monthdatescalendar(
            displayed_month.year,
            displayed_month.month,
        )

    except ValueError:

        # Adjacent-month padding may exceed Python's
        # supported date boundaries.
        valid_dates = [
            date(year, month, day)
            for year, month, day in calendar.itermonthdays3(
                displayed_month.year,
                displayed_month.month,
            )
            if 1 <= year <= 9999
        ]

        calendar_weeks = [
            valid_dates[index:index + 7]
            for index in range(
                0,
                len(valid_dates),
                7,
            )
        ]

    # Group supplied tasks by their persistent due dates.
    tasks_by_day = {}

    for task in tasks:

        if (
            task.due_date.year == displayed_month.year
            and task.due_date.month == displayed_month.month
        ):

            tasks_by_day.setdefault(
                task.due_date,
                [],
            ).append(task)

    # Associate each calendar date with matching tasks.
    calendar_task_weeks = [
        [
            {
                "date": day,
                "tasks": tasks_by_day.get(day, []),
            }
            for day in week
        ]
        for week in calendar_weeks
    ]

    # Calculate previous-month navigation.
    previous_month = None

    if displayed_month != date.min:

        previous_year = displayed_month.year
        previous_number = displayed_month.month - 1

        if previous_number == 0:

            previous_year -= 1
            previous_number = 12

        previous_month = (
            f"{previous_year:04d}-{previous_number:02d}"
        )

    # Calculate next-month navigation.
    next_month = None

    if displayed_month != date(9999, 12, 1):

        next_year = displayed_month.year
        next_number = displayed_month.month + 1

        if next_number == 13:

            next_year += 1
            next_number = 1

        next_month = (
            f"{next_year:04d}-{next_number:02d}"
        )

    return {
        "calendar_weeks": calendar_weeks,
        "calendar_month": displayed_month.month,
        "calendar_year": displayed_month.year,
        "today": today,
        "displayed_month": displayed_month,
        "previous_month": previous_month,
        "next_month": next_month,
        "calendar_task_weeks": calendar_task_weeks,
        "calendar_task_count": sum(
            len(day_tasks)
            for day_tasks in tasks_by_day.values()
        ),
    }