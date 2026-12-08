
"""
Built-in Django administration configuration for TaskFlow.

Account and group management must use TaskFlow's custom
administration services to preserve lifecycle security,
workspace authorization and session invalidation.
"""

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group


# Remove alternative account management endpoints that
# could bypass TaskFlow's account lifecycle services.
admin.site.unregister(get_user_model())

# Prevent direct modification of groups used by
# TaskFlow's internal workspace authorization policies.
admin.site.unregister(Group)

# Keep Django Admin authentication while directing users to protected tools.
admin.site.index_template = "admin/taskflow_index.html"
