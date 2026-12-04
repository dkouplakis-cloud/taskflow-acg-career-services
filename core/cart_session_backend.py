"""
Database sessions with transactional cart rotation.

Django remains responsible for authentication, session
cookies, expiry, encoding, persistence and logout.
"""

from django.conf import settings
from django.contrib.auth import (
    BACKEND_SESSION_KEY,
    HASH_SESSION_KEY,
    SESSION_KEY,
    get_user_model,
)
from django.contrib.sessions.backends.db import (
    SessionStore as DatabaseSessionStore,
)
from django.contrib.sessions.exceptions import SessionInterrupted
from django.contrib.sessions.models import Session
from django.utils import timezone
from django.utils.crypto import constant_time_compare

from .account_identity import (
    AccountIdentityBusyError,
    account_identity_transaction,
)
from .models import UserProfile
from .session_security import SESSION_GENERATION_KEY


class SessionStore(DatabaseSessionStore):
    """Preserve session-owned carts during protected key rotation."""

    def _get_transfer_state(self, old_key, cached_data):

        from catalog.cart import (
            CART_SESSION_KEY,
            is_valid_cart_item_id,
            sanitize_cart,
        )
        from catalog.cart_state_services import (
            LockedCartSession,
            _extract_legacy_attempt,
            _reconcile_legacy_cart,
        )
        from catalog.models import CartState

        record = (
            Session.objects.select_for_update()
            .filter(
                session_key=old_key,
                expire_date__gt=timezone.now(),
            )
            .first()
        )

        if record is None:
            raise SessionInterrupted(
                "The original session is no longer available."
            )

        persisted = record.get_decoded()

        owner = persisted.get(SESSION_KEY)

        # An anonymous session cannot transfer a customer cart.
        if (
            SESSION_KEY not in persisted
            and SESSION_KEY not in cached_data
        ):
            return None

        if (
            not is_valid_cart_item_id(owner)
            or cached_data.get(SESSION_KEY) != owner
        ):
            raise SessionInterrupted(
                "The original session identity is invalid."
            )

        user_id = int(owner)

        backend = persisted.get(BACKEND_SESSION_KEY)

        stored_hash = persisted.get(HASH_SESSION_KEY)
        cached_hash = cached_data.get(HASH_SESSION_KEY)

        generation = persisted.get(SESSION_GENERATION_KEY)

        if (
            backend not in settings.AUTHENTICATION_BACKENDS
            or cached_data.get(BACKEND_SESSION_KEY) != backend
            or not isinstance(stored_hash, str)
            or not stored_hash
            or not isinstance(cached_hash, str)
            or not constant_time_compare(
                stored_hash,
                cached_hash,
            )
            or type(generation) is not int
            or generation < 1
            or type(
                cached_data.get(SESSION_GENERATION_KEY)
            ) is not int
            or cached_data.get(
                SESSION_GENERATION_KEY
            ) != generation
        ):
            raise SessionInterrupted(
                "The original session authorization is invalid."
            )

        if not get_user_model().objects.filter(
            pk=user_id,
            is_active=True,
        ).exists():
            raise SessionInterrupted(
                "The original account is no longer active."
            )

        if not UserProfile.objects.filter(
            user_id=user_id,
            session_generation=generation,
        ).exists():
            raise SessionInterrupted(
                "The original session has been revoked."
            )

        state = (
            CartState.objects.select_for_update()
            .filter(session_id=old_key)
            .first()
        )

        if state is not None:

            if state.user_id != user_id:
                raise SessionInterrupted(
                    "The original cart ownership is invalid."
                )

            return {
                "user_id": user_id,
                "cart": sanitize_cart(state.cart),
                "revision": state.revision + 1,
            }

        legacy = LockedCartSession(
            session_key=old_key,
            user_id=user_id,
            state=None,
            legacy_cart=sanitize_cart(
                persisted.get(CART_SESSION_KEY, {})
            ),
            legacy_attempt=_extract_legacy_attempt(
                persisted
            ),
        )

        return {
            "user_id": user_id,
            "cart": _reconcile_legacy_cart(legacy),
            "revision": 0,
        }

    def cycle_key(self):
        """
        Rotate the session and its authoritative cart atomically.

        Preserve cart selections, never checkout authorization.

        Do not upgrade authentication hashes here. Django's
        native authentication functions remain responsible
        for validating and updating those hashes.
        """

        from catalog.cart import (
            CART_SESSION_KEY,
            CHECKOUT_ATTEMPT_SESSION_KEY,
        )
        from catalog.models import CartState

        original_data = self._session
        original_key = self.session_key
        original_modified = self.modified
        original_accessed = self.accessed

        clean_data = original_data.copy()

        clean_data.pop(CART_SESSION_KEY, None)
        clean_data.pop(CHECKOUT_ATTEMPT_SESSION_KEY, None)

        # A genuinely new anonymous session needs no cart transfer.
        if original_key is None:

            if SESSION_KEY in original_data:
                raise SessionInterrupted(
                    "The authenticated session is unavailable."
                )

            self._session_cache = clean_data

            try:
                return super().cycle_key()
            except Exception:
                self._session_key = original_key
                self._session_cache = original_data
                self.modified = original_modified
                self.accessed = original_accessed
                raise

        try:

            with account_identity_transaction():

                transfer = self._get_transfer_state(
                    original_key,
                    original_data,
                )

                # Remove obsolete legacy cart metadata before
                # Django copies the payload to the new session.
                self._session_cache = clean_data

                super().cycle_key()

                if transfer is not None:

                    CartState.objects.create(
                        session_id=self.session_key,
                        user_id=transfer["user_id"],
                        cart=transfer["cart"],
                        checkout_attempt={},
                        revision=transfer["revision"],
                    )

        except Exception as error:

            # Restore the in-memory session if database
            # rotation or cart transfer was rolled back.
            self._session_key = original_key
            self._session_cache = original_data
            self.modified = original_modified
            self.accessed = original_accessed

            if isinstance(
                error,
                AccountIdentityBusyError,
            ):
                raise SessionInterrupted(
                    "Session rotation is temporarily unavailable. "
                    "Please try again."
                ) from error

            raise
