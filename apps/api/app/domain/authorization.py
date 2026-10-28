"""The authorization policy.

`decide` is a total function of three values and has no I/O, no clock, and no framework. That is what
makes the policy matrix a unit test, and what keeps the security-relevant logic in one place a reader can
check by reading it.

Two functions exist, and the split is the point:

- `decide` answers allow or deny, and **nothing else**. No reason, no code, no detail. A response built
  from it cannot leak why.
- `explain` answers why, for the audit log only. It must never be serialised into a response, and the
  tests assert that it is not.

Collapsing those two into one return value is how "not yours" and "does not exist" end up
distinguishable to a caller.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from app.domain.errors import AuthorizationDenied
from app.domain.identity import Role


class Action(StrEnum):
    """Something an actor may attempt. Names are verbs about a resource, not HTTP methods."""

    READ_SELF = "read_self"
    UPDATE_SELF = "update_self"
    READ_TENANT = "read_tenant"
    MANAGE_MEMBERS = "manage_members"
    READ_AUDIT_LOG = "read_audit_log"
    CREATE_DOCUMENT = "create_document"
    READ_DOCUMENT = "read_document"
    DELETE_DOCUMENT = "delete_document"


@dataclass(frozen=True, slots=True)
class Actor:
    """Who is asking, resolved from a session. Never constructed from request input."""

    user_id: str
    tenant_id: str
    role: Role
    # Profile context for actor-describing endpoints (`/auth/me`). Optional because resolution sites
    # that only need authorization can omit them; `resolve_actor` always fills them.
    email: str | None = None
    display_name: str | None = None
    tenant_slug: str | None = None


@dataclass(frozen=True, slots=True)
class Resource:
    """What is being asked for.

    `tenant_id` is required, not optional. A resource whose tenant is unknown cannot be authorised, and a
    default of "no tenant" would silently become "any tenant" the first time someone forgot to pass it.
    """

    kind: str
    tenant_id: str
    owner_user_id: str | None = None


class Decision(StrEnum):
    """The outcome of a policy check. There is no third value: a reason would be one."""

    ALLOW = "allow"
    DENY = "deny"


# Roles that may act on resources belonging to another user inside the same tenant.
PRIVILEGED_ROLES = frozenset({Role.OWNER, Role.ADMIN})

# Actions each role may perform on tenant-wide resources. Ownership-scoped actions are additionally
# narrowed by OWNERSHIP_SCOPED below.
TENANT_ACTIONS: dict[Role, frozenset[Action]] = {
    Role.OWNER: frozenset(Action),
    Role.ADMIN: frozenset(
        {
            Action.READ_SELF,
            Action.UPDATE_SELF,
            Action.READ_TENANT,
            Action.MANAGE_MEMBERS,
            Action.READ_AUDIT_LOG,
            Action.CREATE_DOCUMENT,
            Action.READ_DOCUMENT,
            Action.DELETE_DOCUMENT,
        }
    ),
    Role.MEMBER: frozenset(
        {
            Action.READ_SELF,
            Action.UPDATE_SELF,
            Action.READ_TENANT,
            Action.CREATE_DOCUMENT,
            Action.READ_DOCUMENT,
            Action.DELETE_DOCUMENT,
        }
    ),
    Role.READER: frozenset(
        {
            Action.READ_SELF,
            Action.UPDATE_SELF,
            Action.READ_TENANT,
            Action.READ_DOCUMENT,
        }
    ),
}

# Actions that a non-privileged role may perform only on resources they own. When the resource reports no
# owner, the tenant-wide grant stands: an unowned resource is not somebody else's.
OWNERSHIP_SCOPED = frozenset({Action.DELETE_DOCUMENT})


def decide(actor: Actor, action: Action, resource: Resource) -> Decision:
    """Decide whether `actor` may perform `action` on `resource`.

    The three checks are ordered from the outermost boundary inward, which is also the order in which a
    reader should reason about them: tenant, then role, then ownership.
    """
    if resource.tenant_id != actor.tenant_id:
        return Decision.DENY

    if action not in TENANT_ACTIONS[actor.role]:
        return Decision.DENY

    if action in OWNERSHIP_SCOPED and resource.owner_user_id is not None:
        owned_by_actor = resource.owner_user_id == actor.user_id
        if not owned_by_actor and actor.role not in PRIVILEGED_ROLES:
            return Decision.DENY

    return Decision.ALLOW


def explain(actor: Actor, action: Action, resource: Resource) -> str:
    """Return the reason behind a decision, **for the audit log only**.

    Never include the result of this function in a response. It names the tenant, the role, and whether
    the resource belongs to the actor, which together are exactly the distinctions a caller must not be
    able to make.

    Call it when `decide` returns DENY, so that a legitimate investigation can reconstruct what happened
    without the API ever having said so.
    """
    if resource.tenant_id != actor.tenant_id:
        return "resource belongs to a different tenant"
    if action not in TENANT_ACTIONS[actor.role]:
        return f"role {actor.role} is not permitted to {action}"
    if (
        action in OWNERSHIP_SCOPED
        and resource.owner_user_id is not None
        and resource.owner_user_id != actor.user_id
        and actor.role not in PRIVILEGED_ROLES
    ):
        return "resource belongs to another user and the role is not privileged"
    return "permitted"


def require(actor: Actor, action: Action, resource: Resource) -> None:
    """Raise `AuthorizationDenied` unless the policy allows the request.

    The raised error carries nothing. A caller that wants a reason must ask `explain` and put it in the
    audit log, deliberately, rather than receiving it by accident.
    """
    if decide(actor, action, resource) is Decision.DENY:
        raise AuthorizationDenied()
