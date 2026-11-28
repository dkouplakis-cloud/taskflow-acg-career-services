import hashlib
import json
from django.contrib.admin.models import LogEntry
from django.contrib.auth import SESSION_KEY, get_user_model
from django.contrib.sessions.models import Session
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import F
from django.db.models.deletion import ProtectedError
from django.db.models.deletion import ProtectedError
from django.utils import timezone
from django.core import signing
from catalog.models import CatalogActivity, CatalogRating, Order
from projects.models import Project, ProjectAccess
from .user_workspace_services import get_workspace_authorization_state
from .account_identity import account_identity_transaction
from .models import StudentRegistrationRequest, UserProfile
from .permissions import WORKSPACE_GROUP_NAMES



def can_manage_account_status(administrator, account):
    """
    Determine whether an administrator may deactivate
    or reactivate the specified account.

    Application roles and Django authentication
    privileges remain independent.
    """

    administrator_profile = getattr(
        administrator,
        "profile",
        None
    )

    # Require an authenticated and active administrator.
    if (
        not administrator.is_authenticated
        or not administrator.is_active
        or administrator_profile is None
        or administrator_profile.role != UserProfile.Role.ADMIN
    ):
        return False

    # Prevent administrators from modifying their
    # own account activation status.
    if administrator.pk == account.pk:
        return False

    account_profile = getattr(
        account,
        "profile",
        None
    )

    # Ordinary administrators cannot manage protected
    # Django accounts or other application administrators.
    if not administrator.is_superuser:

        if account.is_staff or account.is_superuser:
            return False

        if (
            account_profile is not None
            and account_profile.role == UserProfile.Role.ADMIN
        ):
            return False

    return True


def _get_current_administrator(administrator):
    """
    Retrieve current administrator authorization
    directly from the database.
    """

    if not administrator.is_authenticated:

        raise PermissionDenied(
            "Administrator authorization is required."
        )

    User = get_user_model()

    current_administrator = (
        User.objects
        .select_related("profile")
        .filter(
            pk=administrator.pk,
            is_active=True,
            profile__role=UserProfile.Role.ADMIN
        )
        .first()
    )

    if current_administrator is None:

        raise PermissionDenied(
            "An active administrator account is required."
        )

    return current_administrator


def _ensure_administrator_continuity(account):
    """
    Prevent account deactivation from removing
    essential administrative access.
    """

    User = get_user_model()

    account_profile = getattr(
        account,
        "profile",
        None
    )

    if (
        account_profile is None
        or account_profile.role != UserProfile.Role.ADMIN
    ):
        return

    # Identify other active application administrators.
    remaining_administrators = User.objects.filter(
        is_active=True,
        profile__role=UserProfile.Role.ADMIN
    ).exclude(
        pk=account.pk
    )

    if not remaining_administrators.exists():

        raise ValidationError(
            "The last active administrator "
            "cannot be deactivated."
        )

    # Preserve at least one active administrator
    # with Django superuser authority.
    if (
        account.is_superuser
        and not remaining_administrators.filter(
            is_superuser=True
        ).exists()
    ):

        raise ValidationError(
            "The last active superuser administrator "
            "cannot be deactivated."
        )


def _revoke_workspace_authorization(account):
    """
    Remove internal workspace memberships and
    explicit project access grants.

    Unrelated Django groups and business records
    must remain unchanged.
    """

    workspace_groups = list(
        account.groups.filter(
            name__in=WORKSPACE_GROUP_NAMES
        )
    )

    if workspace_groups:

        account.groups.remove(
            *workspace_groups
        )

    # Remove obsolete project authorization records.
    ProjectAccess.objects.filter(
        user_id=account.pk
    ).delete()


def _revoke_account_sessions(account):
    """
    Remove existing unexpired database-backed
    authentication sessions belonging to the account.

    Sessions belonging to other accounts and
    anonymous visitors must remain unaffected.
    """

    account_id = str(account.pk)

    session_keys = []

    # Authentication data is encoded within the
    # Django session, so it must be decoded before
    # identifying the associated account.
    active_sessions = Session.objects.filter(
        expire_date__gt=timezone.now()
    ).only(
        "session_key",
        "session_data"
    )

    for session in active_sessions.iterator(
        chunk_size=200
    ):

        session_data = session.get_decoded()

        authenticated_user_id = session_data.get(
            SESSION_KEY
        )

        if str(authenticated_user_id) == account_id:

            session_keys.append(
                session.session_key
            )

    # Delete only the sessions associated with
    # the account being managed.
    # Process bounded batches of session keys.
    for index in range(
        0,
        len(session_keys),
        200
    ):

        Session.objects.filter(
            session_key__in=session_keys[
                index:index + 200
            ]
        ).delete()

    return len(session_keys)


@account_identity_transaction()
def change_account_status(
    *,
    administrator,
    account_id,
    is_active,
    expected_state_token=None
):
    """
    Safely deactivate or reactivate a user account.

    Administrative authorization, account status,
    workspace permissions and stored authentication
    sessions are handled within one transaction.
    """

    # Independently recheck administrator authority
    # after acquiring the account identity lock.
    current_administrator = (
        _get_current_administrator(administrator)
    )

    User = get_user_model()

    account = (
        User.objects
        .select_related("profile")
        .get(pk=account_id)
    )

    if not can_manage_account_status(
        current_administrator,
        account
    ):

        raise PermissionDenied(
            "You are not authorized to change "
            "this account's activation status."
        )

    # Reject unexpected values supplied by callers.
    if not isinstance(is_active, bool):

        raise ValidationError(
            "A valid account activation status "
            "is required."
        )

    # Bind confirmation to the exact lifecycle operation.
    action = (
        REACTIVATE_ACCOUNT
        if is_active
        else DEACTIVATE_ACCOUNT
    )

    # Recheck the reviewed authorization state after
    # acquiring the shared account identity lock.
    if expected_state_token is not None:

        verify_account_lifecycle_token(
            administrator=current_administrator,
            account=account,
            action=action,
            token=expected_state_token
        )

    # Reject operations that would not change
    # the account's existing activation status.
    if account.is_active == is_active:

        raise ValidationError(
            "The account already has "
            "the requested activation status."
        )

    if not is_active:

        # Ensure that critical administrative
        # access remains available.
        _ensure_administrator_continuity(
            account
        )

    account.is_active = is_active

    account.save(
        update_fields=["is_active"]
    )

    # Advance the stored authentication session generation.
    # Perform the increment directly in the database to
    # prevent stale values and lost generation updates.
    #
    # Both deactivation and reactivation invalidate sessions
    # associated with previous account lifecycle states.
    UserProfile.objects.filter(
        user_id=account.pk
    ).update(
        session_generation=F("session_generation") + 1
    )

    # Refresh the cached profile so the returned account
    # reflects the newly committed generation value.
    profile = getattr(account, "profile", None)

    if profile is not None:

        profile.refresh_from_db(
            fields=["session_generation"]
        )

    # Revoke internal workspace authorization during
    # both transitions. Reactivation must never
    # automatically restore obsolete project access.

    _revoke_workspace_authorization(
        account
    )

    # Remove existing authenticated sessions so
    # the account must authenticate again.
    _revoke_account_sessions(
        account
    )

    return account

def can_delete_account(administrator, account):
    """
    Determine whether an administrator has authority
    to permanently delete the specified account.

    Permanent deletion requires both application
    Administrator and Django superuser privileges.
    """

    if not can_manage_account_status(
        administrator,
        account
    ):
        return False

    # Permanent deletion is restricted to administrators
    # who also possess Django superuser authority.
    return administrator.is_superuser


def get_account_deletion_blockers(account):
    """
    Identify business records and account conditions
    that prevent permanent account deletion.

    This function performs read-only database queries
    and may also be reused by the confirmation interface.
    """

    blockers = []

    # Require explicit deactivation before allowing
    # an irreversible account deletion.
    if account.is_active:

        blockers.append(
            "The account must be deactivated "
            "before permanent deletion."
        )

    # Protect organizational projects and their
    # associated tasks from accidental data loss.
    if Project.objects.filter(
        owner_id=account.pk
    ).exists():

        blockers.append(
            "This account owns existing projects. "
            "Project ownership must be resolved "
            "before permanent deletion."
        )

    # Preserve historical catalogue transactions.
    if Order.objects.filter(
        user_id=account.pk
    ).exists():

        blockers.append(
            "This account has historical orders "
            "and cannot be permanently deleted."
        )

    # Preserve administrative accountability.
    if LogEntry.objects.filter(
        user_id=account.pk
    ).exists():

        blockers.append(
            "This account has administrative log "
            "entries that must be preserved."
        )

    # Preserve the identity of administrators who
    # reviewed student registration applications.
    if StudentRegistrationRequest.objects.filter(
        reviewed_by_id=account.pk
    ).exists():

        blockers.append(
            "This account has reviewed student "
            "registration applications. "
            "The reviewer history must be preserved."
        )

    return tuple(blockers)


@account_identity_transaction()
def delete_account(
    *,
    administrator,
    account_id,
    expected_state_token=None
):
    """
    Permanently delete an eligible inactive account.

    Authorization and business-record dependencies
    are independently rechecked within the transaction
    before performing any destructive operation.

    Returns the deleted account's username so the
    administrative interface can report success.
    """

    # Retrieve current administrator authority
    # after acquiring the account identity lock.
    current_administrator = (
        _get_current_administrator(administrator)
    )

    User = get_user_model()

    account = (
        User.objects
        .select_related("profile")
        .get(pk=account_id)
    )

    # Enforce the stricter permanent deletion policy.
    if not can_delete_account(
        current_administrator,
        account
    ):

        raise PermissionDenied(
            "You are not authorized to permanently "
            "delete this account."
        )

    # Verify that the administrator confirmed deletion
    # using the account's current reviewed state.
    if expected_state_token is not None:

        verify_account_lifecycle_token(
            administrator=current_administrator,
            account=account,
            action=DELETE_ACCOUNT,
            token=expected_state_token
        )

    # Recheck dependencies inside the transaction.
    # Never rely exclusively on a previously displayed
    # confirmation page or client-side validation.
    blockers = get_account_deletion_blockers(
        account
    )

    if blockers:

        raise ValidationError(
            list(blockers)
        )

    # Preserve the username before deleting the
    # account instance for administrative feedback.
    deleted_username = account.username

    # Remove any remaining internal authorization
    # and existing authenticated sessions.
    _revoke_workspace_authorization(
        account
    )

    _revoke_account_sessions(
        account
    )

    try:

        # Django removes eligible dependent records
        # while enforcing protected relationships.
        account.delete()

    except ProtectedError as exc:

        # Preserve the transaction rollback and return
        # controlled feedback without exposing details
        # about protected records.
        raise ValidationError(
            "This account cannot be permanently "
            "deleted because protected records exist."
        ) from exc

    return deleted_username

# Supported account lifecycle operations.
DEACTIVATE_ACCOUNT = "deactivate"
REACTIVATE_ACCOUNT = "reactivate"
DELETE_ACCOUNT = "delete"

# Separate lifecycle tokens from workspace tokens.
LIFECYCLE_STATE_SALT = "taskflow.account.lifecycle"
LIFECYCLE_STATE_MAX_AGE = 1800


class AccountLifecycleStateChangedError(ValidationError):
    """Reject invalid or outdated lifecycle confirmations."""

def get_account_lifecycle_state(account, action):
    """
    Capture the account state relevant to the
    requested administrative lifecycle operation.
    """

    if action not in (
        DEACTIVATE_ACCOUNT,
        REACTIVATE_ACCOUNT,
        DELETE_ACCOUNT,
    ):
        raise ValidationError(
            "Invalid account lifecycle operation."
        )

    profile = getattr(account, "profile", None)

    state = {
        "username": account.username,
        "first_name": account.first_name,
        "last_name": account.last_name,
        "email": account.email,
        "date_joined": account.date_joined.isoformat(),
        "is_active": account.is_active,
        "is_staff": account.is_staff,
        "is_superuser": account.is_superuser,
        "role": profile.role if profile else None,
        "workspace": (
            get_workspace_authorization_state(account)
        ),
    }

    # Permanent deletion requires additional review
    # because personal records will also be removed.
    if action == DELETE_ACCOUNT:

        state["deletion"] = {
            "blockers": list(
                get_account_deletion_blockers(account)
            ),
            "ratings": CatalogRating.objects.filter(
                user_id=account.pk
            ).count(),
            "activities": CatalogActivity.objects.filter(
                user_id=account.pk
            ).count(),
            "groups": list(
                account.groups.order_by("name")
                .values_list("name", flat=True)
            ),
            "avatar": (
                str(profile.avatar)
                if profile and profile.avatar
                else ""
            ),
        }

    return state

def _lifecycle_state_fingerprint(state):
    """Generate a deterministic authorization fingerprint."""

    serialized_state = json.dumps(
        state,
        sort_keys=True,
        separators=(",", ":")
    )

    return hashlib.sha256(
        serialized_state.encode("utf-8")
    ).hexdigest()

def create_account_lifecycle_token(
    *,
    administrator,
    account,
    action,
    state
):
    """
    Sign the reviewed account state and bind it
    to the administrator, target and operation.
    """

    return signing.dumps(
        {
            "administrator_id": administrator.pk,
            "account_id": account.pk,
            "action": action,
            "fingerprint": (
                _lifecycle_state_fingerprint(state)
            ),
        },
        salt=LIFECYCLE_STATE_SALT
    )

def verify_account_lifecycle_token(
    *,
    administrator,
    account,
    action,
    token
):
    """
    Verify token integrity, expiration, identity,
    operation and current account state.
    """

    try:

        submitted_state = signing.loads(
            token,
            salt=LIFECYCLE_STATE_SALT,
            max_age=LIFECYCLE_STATE_MAX_AGE
        )

    except signing.BadSignature as exc:

        raise AccountLifecycleStateChangedError(
            "The account confirmation is invalid "
            "or has expired. Review the current "
            "account details before continuing."
        ) from exc

    current_state = get_account_lifecycle_state(
        account,
        action
    )

    expected_state = {
        "administrator_id": administrator.pk,
        "account_id": account.pk,
        "action": action,
        "fingerprint": (
            _lifecycle_state_fingerprint(current_state)
        ),
    }

    if submitted_state != expected_state:

        raise AccountLifecycleStateChangedError(
            "The account details or permissions have "
            "changed, or this confirmation belongs to "
            "a different operation. Review the current "
            "account details before continuing."
        )