"""Domain errors.

Two of these are security-relevant and are deliberately information-free:

`AuthenticationFailed` and `AuthorizationDenied` carry **no reason**. Not an attribute, not a message,
not a code. A reason in an exception is a reason one careless error handler away from a response body,
and the difference between "this document belongs to another tenant" and "this document does not exist"
is exactly what an attacker is probing for.

The real reason is recorded in the audit log by the use case that denies, never by the caller that
reports. See `app.domain.authorization.explain`, which exists for that single purpose.
"""

from __future__ import annotations


class DomainError(Exception):
    """Base class for everything this layer raises."""


class InvalidValue(DomainError):
    """A value failed validation. Not security-relevant: it describes the caller's own input."""


class InvalidEmail(InvalidValue):
    """The supplied address is not usable as an account identifier."""


class InvalidDisplayName(InvalidValue):
    """The supplied display name is not usable."""


class AccountAlreadyExists(InvalidValue):
    """An account already exists for the supplied address.

    Deliberately NOT a security-relevant failure, and it is worth being explicit about why it is not
    treated like the two below. Registration cannot hide whether an address is taken without also
    refusing to tell a legitimate person that their own account exists, which requires an
    email-verification flow to resolve properly. That flow is not in this package.

    Known gap, narrowed rather than papered over: registration still enumerates addresses to a
    determined prober (a 409 with a random tenant slug implies the address exists). What is
    uniform now: duplicate email and duplicate tenant slug answer the identical generic 409, and
    the web surfaces a dedicated conflict message instead of silently logging the caller in
    (CHECK 1.3, 2026-10-28). Closing the residual probe requires the email-verification flow,
    which is still not in this package.
    """


class AuthenticationFailed(DomainError):
    """Every authentication failure, with no indication of which one.

    Unknown account, wrong password, expired session, revoked session, malformed session: one type. The
    transport maps it to a single response, so the shape and timing of a failure cannot be used to learn
    whether an account exists.
    """


class AuthorizationDenied(DomainError):
    """Every authorization failure, with no indication of which one.

    Wrong tenant, insufficient role, missing resource, someone else's resource: one type. The transport
    maps it to a single response, so a caller cannot distinguish "not yours" from "does not exist".
    """


class InvalidUploadState(InvalidValue):
    """An upload was asked to do something its status does not allow."""


class UploadExpired(InvalidUploadState):
    """An upload passed its expiry before the operation that needed it.

    A subclass rather than a plain `InvalidUploadState` because expiry is not the caller's input being
    wrong: the resource changed while they worked. The transport may one day want a different response
    for it; the domain can say so without anyone re-classifying strings.
    """


class SizeQuotaExceeded(InvalidValue):
    """A declared or actual upload size is over the configured quota."""


class InvalidJobState(InvalidValue):
    """A job was asked to do something its status does not allow.

    Same family as `InvalidUploadState`: it describes a state machine refusal, not a secret. The real
    current status reaches the audit log through the use case that refused, never through a caller that
    echoes the message.
    """


class JobProgressGap(DomainError):
    """A progress stream no longer retains the event a reader asked to continue from.

    Package F1-05 scope decision 5: gap handling is refetch, not replay-forever. A `JobProgressBus`
    raises this when `read` is given a `after` identifier it never saw or has already trimmed from its
    retention window, instead of silently guessing where to resume. The consumer (the SSE endpoint)
    answers it with a gap signal telling the client to refetch job state and continue from the tail —
    a stale reconnect can therefore never be served from a wrong position, and a stream id can never
    be used to probe another job's history.
    """
