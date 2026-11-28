
"""
URL configuration for TaskFlow personal accounts.

All routes operate exclusively on the authenticated
account without accepting external user identifiers.
"""

from django.urls import path

from .profile_views import (
    profile_detail,
    profile_edit,
    personal_dashboard,
)


app_name = "profile"


urlpatterns = [
    # Personalized career services dashboard.
    path(
        "dashboard/",
        personal_dashboard,
        name="dashboard"
    ),

    # Display the authenticated user's profile.
    path(
        "profile/",
        profile_detail,
        name="detail"
    ),

    # Manage personal information and profile pictures.
    path(
        "profile/edit/",
        profile_edit,
        name="edit"
    ),
]