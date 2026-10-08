"""Response and error schemas that form the public API contract.

Named models, not inline dictionaries: an inline anonymous object cannot be referenced from the
generated client, cannot express a shared error envelope, and cannot be diffed meaningfully.

See docs/architecture/api-contract.md for the conventions these models implement.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class HealthStatus(BaseModel):
    """Liveness probe result.

    Reports only that the process is serving requests. Dependency readiness is expressed through
    Compose health checks, not here, so that a degraded dependency cannot make the API container look
    dead and be restarted.
    """

    model_config = ConfigDict(extra="forbid")

    status: str = Field(description="Literal 'ok' when the process is serving requests.", examples=["ok"])
    service: str = Field(description="Service name.", examples=["api"])
    version: str = Field(description="API contract version (info.version of the OpenAPI document).")
    app_env: str = Field(description="Deployment environment.", examples=["development"])
    model_mode: str = Field(description="Active model policy.", examples=["disabled"])


class ErrorDetail(BaseModel):
    """A single, field-level problem inside an error envelope."""

    model_config = ConfigDict(extra="forbid")

    field: str | None = Field(
        default=None,
        description="Dot-separated location of the offending value, when it is a single field.",
        examples=["body.upload_bytes"],
    )
    issue: str = Field(description="What is wrong, in human-readable form.")


class ErrorBody(BaseModel):
    """The error payload."""

    model_config = ConfigDict(extra="forbid")

    code: str = Field(
        description="Stable, machine-readable code. Clients branch on this, never on the message.",
        examples=["not_found"],
    )
    message: str = Field(
        description="Human-readable summary. Safe to display, and never contains internals.",
    )
    details: list[ErrorDetail] = Field(
        default_factory=list,
        description="Field-level problems, empty when the failure is not field-specific.",
    )


class ErrorEnvelope(BaseModel):
    """Every failure response, regardless of status code, has exactly this shape."""

    model_config = ConfigDict(extra="forbid")

    error: ErrorBody
    request_id: str = Field(
        description=(
            "Identifier of the request. Echoed in the X-Request-ID response header and in logs, so a "
            "reported failure can be traced without exposing internals."
        )
    )
