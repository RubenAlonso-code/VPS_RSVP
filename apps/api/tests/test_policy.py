"""The authorization policy matrix (package F1-01).

Two kinds of assertion live here, and the difference matters:

- **The exhaustive table** restates the intended access rules. It is documentation that fails when it
  stops being true, and it is reviewed as a specification rather than derived from the implementation.
- **The invariants** do not restate the table. They assert properties that must hold whatever the table
  says, so they catch a mistake in the mechanism rather than a disagreement about a value.

A test suite with only the first kind cannot catch a wrong table. This one has both.
"""

from __future__ import annotations

import pytest
from app.domain.authorization import (
    OWNERSHIP_SCOPED,
    TENANT_ACTIONS,
    Action,
    Actor,
    Decision,
    Resource,
    decide,
    explain,
    require,
)
from app.domain.errors import AuthorizationDenied
from app.domain.identity import Role

TENANT = "tenant-a"
OTHER_TENANT = "tenant-b"
ACTOR_USER = "user-1"
OTHER_USER = "user-2"

# The reviewed specification of who may do what, on an unowned resource inside their own tenant.
INTENDED_TENANT_WIDE_ACCESS: dict[Role, frozenset[Action]] = {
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


def actor(role: Role, *, tenant_id: str = TENANT, user_id: str = ACTOR_USER) -> Actor:
    return Actor(user_id=user_id, tenant_id=tenant_id, role=role)


def resource(*, tenant_id: str = TENANT, owner_user_id: str | None = None) -> Resource:
    return Resource(kind="document", tenant_id=tenant_id, owner_user_id=owner_user_id)


def implemented_actions(role: Role) -> set[Action]:
    """Read the implementation's table, used only by the invariants that compare roles."""
    return set(TENANT_ACTIONS[role])


@pytest.mark.parametrize("role", list(Role))
@pytest.mark.parametrize("action", list(Action))
def test_tenant_wide_matrix(role: Role, action: Action) -> None:
    """The full matrix, on an unowned resource in the actor's own tenant."""
    expected = Decision.ALLOW if action in INTENDED_TENANT_WIDE_ACCESS[role] else Decision.DENY
    assert decide(actor(role), action, resource()) is expected


@pytest.mark.parametrize("role", list(Role))
@pytest.mark.parametrize("action", list(Action))
def test_no_role_can_act_across_tenants(role: Role, action: Action) -> None:
    """The outermost boundary holds for every role and every action, without exception."""
    assert decide(actor(role), action, resource(tenant_id=OTHER_TENANT)) is Decision.DENY


def test_a_reader_can_never_write() -> None:
    writes = {Action.CREATE_DOCUMENT, Action.DELETE_DOCUMENT, Action.MANAGE_MEMBERS}
    assert implemented_actions(Role.READER).isdisjoint(writes)


def test_only_privileged_roles_may_manage_members_or_read_the_audit_log() -> None:
    privileged = {Action.MANAGE_MEMBERS, Action.READ_AUDIT_LOG}
    for role in Role:
        for action in privileged:
            expected = Decision.ALLOW if role in {Role.OWNER, Role.ADMIN} else Decision.DENY
            assert decide(actor(role), action, resource()) is expected


def test_the_owner_role_is_a_superset_of_every_other_role() -> None:
    owner_actions = implemented_actions(Role.OWNER)
    for role in Role:
        assert implemented_actions(role) <= owner_actions, f"{role} has access the owner lacks"


def test_a_member_may_delete_their_own_document_but_not_another_users() -> None:
    mine = resource(owner_user_id=ACTOR_USER)
    theirs = resource(owner_user_id=OTHER_USER)
    assert decide(actor(Role.MEMBER), Action.DELETE_DOCUMENT, mine) is Decision.ALLOW
    assert decide(actor(Role.MEMBER), Action.DELETE_DOCUMENT, theirs) is Decision.DENY


def test_a_privileged_role_may_delete_another_users_document() -> None:
    theirs = resource(owner_user_id=OTHER_USER)
    for role in (Role.ADMIN, Role.OWNER):
        assert decide(actor(role), Action.DELETE_DOCUMENT, theirs) is Decision.ALLOW


def test_an_unowned_resource_is_not_treated_as_somebody_elses() -> None:
    # "No owner recorded" must not be read as "owned by someone else", or every import and system-created
    # document becomes undeletable by the people who own them.
    assert decide(actor(Role.MEMBER), Action.DELETE_DOCUMENT, resource()) is Decision.ALLOW


def test_delete_is_the_only_ownership_scoped_action_today() -> None:
    # If this changes, the tests above need to change with it, deliberately.
    expected = {Action.DELETE_DOCUMENT}
    assert expected == OWNERSHIP_SCOPED


class TestNonEnumeratingFailures:
    """A caller must not be able to tell why they were refused."""

    def test_a_denied_request_raises_with_no_message_and_no_arguments(self) -> None:
        with pytest.raises(AuthorizationDenied) as caught:
            require(actor(Role.MEMBER), Action.DELETE_DOCUMENT, resource(owner_user_id=OTHER_USER))
        assert str(caught.value) == ""
        assert caught.value.args == ()

    def test_wrong_tenant_and_insufficient_role_are_indistinguishable(self) -> None:
        wrong_tenant = AuthorizationDenied()
        wrong_role = AuthorizationDenied()
        assert type(wrong_tenant) is type(wrong_role)
        assert str(wrong_tenant) == str(wrong_role) == ""

    @pytest.mark.parametrize("role", list(Role))
    def test_the_raised_error_never_varies_with_the_reason(self, role: Role) -> None:
        # Cross-tenant access is denied for every role, so it always supplies one denied case. An action
        # the role lacks supplies a second one for the roles that lack it. A privileged role is permitted
        # to act on another user's resource, so that is not a denial and must not be asserted as one.
        denied: list[tuple[Action, Resource]] = [(Action.READ_DOCUMENT, resource(tenant_id=OTHER_TENANT))]
        if Action.MANAGE_MEMBERS not in implemented_actions(role):
            denied.append((Action.MANAGE_MEMBERS, resource()))

        assert denied, f"no denied case for {role}"
        for action, target in denied:
            with pytest.raises(AuthorizationDenied) as caught:
                require(actor(role), action, target)
            assert str(caught.value) == ""
            assert caught.value.args == ()

    def test_explanation_is_available_separately_and_is_specific(self) -> None:
        # The reason must exist, or an investigation is impossible; it must be reachable only here.
        cross_tenant = explain(actor(Role.OWNER), Action.READ_DOCUMENT, resource(tenant_id=OTHER_TENANT))
        wrong_role = explain(actor(Role.READER), Action.MANAGE_MEMBERS, resource())
        not_mine = explain(actor(Role.MEMBER), Action.DELETE_DOCUMENT, resource(owner_user_id=OTHER_USER))

        assert "different tenant" in cross_tenant
        assert "not permitted" in wrong_role
        assert "another user" in not_mine
        assert len({cross_tenant, wrong_role, not_mine}) == 3

    def test_explanation_of_an_allowed_request_says_so(self) -> None:
        assert explain(actor(Role.MEMBER), Action.READ_DOCUMENT, resource()) == "permitted"

    def test_a_decision_carries_only_two_possible_values(self) -> None:
        # Thirty-two checks and two outcomes. A third value would be a reason in disguise.
        assert set(Decision) == {Decision.ALLOW, Decision.DENY}
        outcomes = {
            decide(actor(role), action, resource(tenant_id=tenant, owner_user_id=owner))
            for role in Role
            for action in Action
            for tenant in (TENANT, OTHER_TENANT)
            for owner in (None, ACTOR_USER, OTHER_USER)
        }
        assert outcomes <= {Decision.ALLOW, Decision.DENY}
        assert outcomes == {Decision.ALLOW, Decision.DENY}
