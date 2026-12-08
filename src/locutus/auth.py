"""
Auth middleware (Auth Requirements spec, M6): three decorators route
handlers use to gate access, plus the identity-resolution and permission
logic they share.

Every read of a user/resource/token document here goes through the storage
abstraction layer (locutus.persistence()) rather than pymongo/Firestore
directly, so this module works unmodified on both backends.
"""

import hashlib
import logging
from collections.abc import Callable
from datetime import UTC, datetime
from functools import wraps
from typing import TypedDict, cast, overload

from flask import g, request, session
from flask.typing import ResponseReturnValue

import locutus
from locutus.api import default_headers
from locutus.model.user import User
from locutus.model.visibility import Visibility

logger = logging.getLogger(__name__)

TOKEN_PREFIX = "lct_"
_BEARER_PREFIX = "Bearer "

_RouteBound = Callable[..., ResponseReturnValue]


class CurrentUser(TypedDict):
    user_id: str
    institutionIds: list[str]
    role: str


def hash_token(token: str) -> str:
    """SHA-256 of a raw API token. Tokens are long and random (M8), so
    speed isn't a concern -- shared here so token creation (M9) and lookup
    (this module) always hash the same way."""
    return hashlib.sha256(token.encode()).hexdigest()


def _user_context(user_doc: dict) -> CurrentUser:
    return {
        "user_id": user_doc["id"],
        "institutionIds": user_doc.get("institutionIds", []),
        "role": user_doc.get("role", User.Role.User),
    }


def _resolve_via_token(token: str) -> CurrentUser | None:
    token_doc = locutus.persistence().get_api_token(hash_token(token))
    if token_doc is None:
        return None

    # Revocation keeps the document (for incident review) rather than
    # deleting it, so a hash match alone doesn't mean the token is live.
    if token_doc.get("revokedAt") is not None:
        return None

    expires_at = token_doc.get("expiresAt")
    if expires_at is not None:
        # pymongo returns naive datetimes by default even though we always
        # write UTC-aware ones (M8) -- normalize before comparing, or a
        # naive-vs-aware comparison raises instead of just being wrong.
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        if expires_at < datetime.now(UTC):
            return None

    user_doc = locutus.persistence().get_user(token_doc["userId"])
    if user_doc is None:
        return None

    # Off-boarding (S4) -- a disabled account's existing tokens stop
    # working on their very next call, same as require_auth itself never
    # having resolved anyone. Checked here rather than at token-creation
    # time, since an account can be disabled after a token already exists.
    if user_doc.get("disabledAt") is not None:
        return None

    # Fire-and-forget per M6 -- a failure here must never fail the request
    # this token is actually trying to make.
    try:
        token_id = token_doc.get("id") or str(token_doc.get("_id"))
        locutus.persistence().update_token_last_used(token_id)
    except Exception:
        logger.exception("Failed to update API token lastUsedAt")

    return _user_context(user_doc)


def _resolve_via_session() -> CurrentUser | None:
    user_id = session.get("user_id")
    if not user_id:
        return None

    user_doc = locutus.persistence().get_user(user_id)
    if user_doc is None:
        return None

    # Off-boarding (S4) -- an already-active session stops working on the
    # very next request after an admin disables the account, with no need
    # to separately hunt down and delete the session document itself.
    if user_doc.get("disabledAt") is not None:
        return None

    return _user_context(user_doc)


def _resolve_identity() -> tuple[CurrentUser | None, bool]:
    """Returns (user, resolved_via_api_token). Path B (API token) is tried
    first since a Bearer lct_ header unambiguously means Path B; anything
    else falls back to the session (Path A)."""
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith(_BEARER_PREFIX):
        token = auth_header[len(_BEARER_PREFIX) :]
        if token.startswith(TOKEN_PREFIX):
            return _resolve_via_token(token), True

    return _resolve_via_session(), False


def _granted_role(access: dict, current_user: CurrentUser) -> str | None:
    """The strongest role current_user holds through access.institutions
    or access.users, or None if neither grants anything."""
    institutions = access.get("institutions") or {}
    users = access.get("users") or {}
    roles = [
        institutions[i] for i in current_user["institutionIds"] if i in institutions
    ]
    if current_user["user_id"] in users:
        roles.append(users[current_user["user_id"]])
    if "editor" in roles:
        return "editor"
    return roles[0] if roles else None


def get_permission(resource: dict, current_user: CurrentUser) -> str | None:
    """Returns "editor", "viewer", or None, per the M5 access matrix.

    visibility is a switch, not a stacked set of checks -- exactly one of
    Institution/Restricted/Registered/Public governs a resource's default
    access. Owner always gets "editor" regardless of visibility. A resource
    saved before M4 (no visibility key at all) reads as Registered, per
    that migration decision -- any authenticated user, same as "public"
    meant before this enum existed.
    """
    # Persisted as owner_id (snake_case), matching this codebase's field
    # naming convention -- not the spec doc's ownerId, which was sketched
    # without seeing the actual schema (see the Phase 1.3 note).
    if resource.get("owner_id") == current_user["user_id"]:
        return "editor"

    visibility = resource.get("visibility") or Visibility.Registered
    access = resource.get("access") or {}
    institutions = access.get("institutions") or {}

    if visibility == Visibility.Institution:
        for institution_id in current_user["institutionIds"]:
            if institution_id in institutions:
                return institutions[institution_id]
        return None

    if visibility == Visibility.Restricted:
        users = access.get("users") or {}
        return users.get(current_user["user_id"])

    if visibility in (Visibility.Registered, Visibility.Public):
        # Visibility only decides who can *see* a resource by default; an
        # explicit grant still decides who can edit it. Every new resource
        # grants its creator's institutions "editor"
        # (new_resource_access_fields), so this is what lets colleagues at
        # the same institution edit each other's studies. Without it, those
        # grants did nothing at the default visibility and only the owner
        # could edit.
        granted = _granted_role(access, current_user)
        if granted is not None:
            return granted
        # A resource that predates ownership (M4) has no real owner and no
        # institution has ever been granted access to it -- there's no way
        # to know who it "belongs" to, so any real institution member gets
        # editor rather than being locked out of something nobody was ever
        # assigned. Keyed on owner_id rather than "access is missing
        # entirely": PUT-as-upsert preserves owner_id but every model
        # always re-saves access as at least {} (its constructor default),
        # so a legacy resource picks up an explicit-but-empty access dict
        # the moment anyone even attempts to edit it, without ever
        # acquiring a real owner -- owner_id is the only signal that
        # survives that. A caller who isn't a member of any institution
        # still doesn't get a free pass here -- just ordinary viewer access.
        if (
            resource.get("owner_id") is None
            and not institutions
            and current_user["institutionIds"]
        ):
            return "editor"
        # Public isn't enforced yet (W3) -- every caller already had to
        # authenticate to get here, so it behaves like Registered for now.
        return "viewer"

    return None


def filter_readable(resources: list[dict], current_user: CurrentUser) -> list[dict]:
    """Filters a list of raw resource docs down to ones current_user can
    read. For "list everything" endpoints (Tables.get, Studies.get, etc.)
    that have no single id to gate on with require_read_access -- centralized
    here, rather than duplicated per handler, specifically so that a future
    change (e.g. full discoverability across institutions) is one change to
    this function instead of editing every list handler."""
    return [r for r in resources if get_permission(r, current_user) is not None]


def readable_ids(
    resource_type: str, ids: list[str], current_user: CurrentUser
) -> tuple[list[str], list[str]]:
    """Splits ids into (readable, omitted) against resource_type, per
    current_user's read access -- for aggregate endpoints (M11, e.g.
    CombinedHarmony) that must silently skip inaccessible resources rather
    than 403ing the whole request, while still reporting what was left out.
    omitted covers both nonexistent ids and ones current_user can't read;
    the two aren't distinguished, matching every other read-access check in
    this module -- existence itself isn't revealed to a caller who can't
    read the resource."""
    readable = []
    omitted = []
    for resource_id in ids:
        resource = locutus.persistence().get_resource(resource_type, resource_id)
        if resource is not None and get_permission(resource, current_user) is not None:
            readable.append(resource_id)
        else:
            omitted.append(resource_id)
    return readable, omitted


def forbidden_write_ids(
    resource_type: str, ids: list[str], current_user: CurrentUser
) -> list[str]:
    """Returns which of ids exist but current_user lacks write access to --
    for batch write endpoints (M12, e.g. SideLoad) that must reject the
    whole request before writing anything if any referenced resource isn't
    writable, rather than partially applying the batch. Missing ids are NOT
    included -- resource-not-found is a separate error path the caller
    already handles on its own."""
    forbidden = []
    for resource_id in ids:
        resource = locutus.persistence().get_resource(resource_type, resource_id)
        if resource is not None and get_permission(resource, current_user) != "editor":
            forbidden.append(resource_id)
    return forbidden


def new_resource_access_fields(current_user: CurrentUser) -> dict:
    """owner_id/access fields (M4) for a resource being created right now.
    Always call this for the actual values rather than trusting anything a
    client sent for these fields in the request body -- a caller could
    otherwise hand themselves ownership or editor access on behalf of an
    institution they don't belong to."""
    return {
        "owner_id": current_user["user_id"],
        "access": {
            "institutions": dict.fromkeys(current_user["institutionIds"], "editor"),
            "users": {},
        },
    }


VALID_INSTITUTION_ROLES = ("editor", "viewer")


def set_institution_access(
    resource_type: str, resource_id: str, institution_id: str, role: str
) -> dict:
    """Adds or updates institution_id's role in a resource's
    access.institutions map (S1). Any editor -- not just the owner -- can
    call this; it's meant to sit behind the same require_write_access gate
    as any other edit to the resource. Returns the updated resource dict."""
    resource = locutus.persistence().get_resource(resource_type, resource_id)
    assert resource is not None  # caller's require_write_access already confirmed this
    access = resource.get("access") or {"institutions": {}, "users": {}}
    institutions = access.get("institutions") or {}
    institutions[institution_id] = role
    access["institutions"] = institutions
    resource["access"] = access
    locutus.persistence().collection(resource_type).document(resource_id).update(
        {"access": access}
    )
    return resource


def remove_institution_access(
    resource_type: str, resource_id: str, institution_id: str
) -> bool:
    """Removes institution_id from a resource's access.institutions map, if
    present (S1). Returns whether it was actually present, so the caller
    can 404 vs. 200 -- matching the existing remove-from-list precedent
    elsewhere in this codebase (e.g. StudyEdit.delete/remove_dd)."""
    resource = locutus.persistence().get_resource(resource_type, resource_id)
    assert resource is not None  # caller's require_write_access already confirmed this
    access = resource.get("access") or {}
    institutions = access.get("institutions") or {}
    if institution_id not in institutions:
        return False
    del institutions[institution_id]
    access["institutions"] = institutions
    locutus.persistence().collection(resource_type).document(resource_id).update(
        {"access": access}
    )
    return True


VALID_VISIBILITY_TOGGLES = (
    Visibility.Institution,
    Visibility.Registered,
    Visibility.Public,
)


def set_visibility(
    resource_type: str, resource_id: str, visibility: Visibility
) -> dict:
    """Sets a resource's visibility (S2). Owner-only -- unlike institution
    access above, callers must check ownership themselves before calling
    this; require_write_access alone (any editor) isn't a strict enough
    gate for changing who can see a resource at all. Restricted isn't a
    valid target here -- it's driven by explicit per-user grants (C2, not
    yet built), not a plain toggle value. Returns the updated resource
    dict."""
    resource = locutus.persistence().get_resource(resource_type, resource_id)
    assert resource is not None  # caller's require_write_access already confirmed this
    resource["visibility"] = visibility
    locutus.persistence().collection(resource_type).document(resource_id).update(
        {"visibility": visibility}
    )
    return resource


@overload
def require_auth[Route: _RouteBound](f: Route) -> Route: ...
@overload
def require_auth[Route: _RouteBound](
    f: None = None, *, interactive_only: bool = False
) -> Callable[[Route], Route]: ...


def require_auth(f=None, *, interactive_only: bool = False):
    """Resolves the caller's identity (Path A: session, or Path B: an
    lct_ API token) and sets g.current_user. 401s if neither resolves.

    interactive_only=True additionally 403s a request resolved via an API
    token -- for endpoints like token creation (M9) that must not let a
    token mint another token.
    """

    def decorator[Route: _RouteBound](func: Route) -> Route:
        @wraps(func)
        def wrapped(*args, **kwargs):
            user, via_token = _resolve_identity()
            if user is None:
                return {"message": "Authentication required"}, 401, default_headers
            if interactive_only and via_token:
                return (
                    {"message": "This action requires an interactive session"},
                    403,
                    default_headers,
                )
            g.current_user = user
            return func(*args, **kwargs)

        # wraps() can't tell pyright that a wrapper adding new early-return
        # branches (401/403 tuples) still honors func's declared signature
        # from the caller's perspective -- it does (those are valid Flask
        # responses too), so this is a real cast, not a suppression.
        return cast(Route, wrapped)

    if f is not None:
        return decorator(f)
    return decorator


def require_admin[Route: _RouteBound](func: Route) -> Route:
    """Resolves identity like require_auth, and additionally 403s any
    non-admin caller. Independent of the resource-level editor/viewer
    roles below -- this is the system-level role from the User model."""

    @wraps(func)
    def wrapped(*args, **kwargs):
        user, _ = _resolve_identity()
        if user is None:
            return {"message": "Authentication required"}, 401, default_headers
        if user["role"] != User.Role.Admin:
            return {"message": "Admin access required"}, 403, default_headers
        g.current_user = user
        return func(*args, **kwargs)

    return cast(Route, wrapped)


def _require_resource_access[Route: _RouteBound](
    resource_type: str, id_param: str, need_write: bool, allow_create: bool = False
) -> Callable[[Route], Route]:
    def decorator(func: Route) -> Route:
        @wraps(func)
        def wrapped(*args, **kwargs):
            user, _ = _resolve_identity()
            if user is None:
                return {"message": "Authentication required"}, 401, default_headers

            resource_id = kwargs.get(id_param)
            resource = locutus.persistence().get_resource(resource_type, resource_id)
            if resource is None:
                if not allow_create:
                    return (
                        {"message": f"{resource_type} not found: {resource_id}"},
                        404,
                        default_headers,
                    )
            else:
                permission = get_permission(resource, user)
                allowed = (
                    permission == "editor" if need_write else permission is not None
                )
                if not allowed:
                    return {"message": "Forbidden"}, 403, default_headers

            g.current_user = user
            return func(*args, **kwargs)

        return cast(Route, wrapped)

    return decorator


def require_read_access[Route: _RouteBound](
    resource_type: str, id_param: str
) -> Callable[[Route], Route]:
    """404s if resource_type/id_param (a URL kwarg) doesn't exist; 403s if
    it exists but current_user has neither owner, institution, nor public
    access. For a Simple-derived entity (a vote, a comment), pass the
    nearest Serializable ancestor's resource_type/id_param instead -- e.g.
    a vote nested under /Terminology/<id>/... decorates as
    ("Terminology", "id"), not as the vote itself."""
    return _require_resource_access(resource_type, id_param, need_write=False)


def require_write_access[Route: _RouteBound](
    resource_type: str, id_param: str
) -> Callable[[Route], Route]:
    """Same as require_read_access, but 403s unless current_user is the
    owner or has editor access via their institution/user grant."""
    return _require_resource_access(resource_type, id_param, need_write=True)


def require_write_access_or_create[Route: _RouteBound](
    resource_type: str, id_param: str
) -> Callable[[Route], Route]:
    """Like require_write_access, but a resource that doesn't yet exist is
    let through rather than 404ing -- for PUT-as-upsert endpoints that can
    create a resource at a caller-chosen id (Table/Study/Terminology's
    PUT-by-id all do this). The handler is responsible for stamping
    ownership itself, via new_resource_access_fields(), when it turns out
    to be a create rather than an update."""
    return _require_resource_access(
        resource_type, id_param, need_write=True, allow_create=True
    )
