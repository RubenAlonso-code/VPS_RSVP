"""The model-gateway domain contract and the generation policy matrix (F7-01, ADR 0038).

`ModelGateway` is a domain port beside the other application ports: adapters implement it, and
domain/application modules never import a provider SDK (S4, pinned by an import-direction test).
The policy matrix is a pure core decided before any adapter sees the request: denial
short-circuits, so denied content never reaches a provider (D3). Disabled mode is fully
supported — a typed honest denial, not an error path (D4).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol


class GatewayMode(StrEnum):
    """The configured dispatch posture (settings.model_mode)."""

    DISABLED = "disabled"
    LOCAL = "local"
    CLOUD = "cloud"
    HYBRID = "hybrid"


class DocumentAiPolicy(StrEnum):
    """The document owner's AI-processing decision for one document."""

    UNSET = "unset"
    ALLOWED = "allowed"
    BLOCKED = "blocked"


_EMAIL_PATTERN = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_LONG_DIGIT_RUN = re.compile(r"\d{7,}")


def redact_prompt(prompt: str) -> str:
    """Strip obvious personal identifiers before any adapter call (ADR 0038 D6).

    Conservative by design: email addresses and digit runs of seven or more become typed
    placeholders; ordinary text — including short numbers — passes untouched.
    """
    redacted = _EMAIL_PATTERN.sub("[EMAIL]", prompt)
    redacted = _LONG_DIGIT_RUN.sub("[NUM]", redacted)
    return redacted


@dataclass(frozen=True)
class PolicyDecision:
    """The outcome of the pure policy matrix, with the reason when denied."""

    allowed: bool
    reason: str | None


@dataclass(frozen=True)
class PolicyDenied(Exception):
    """A typed denial raised by the gateway before any adapter call."""

    reason: str

    def __str__(self) -> str:
        return f"generation denied by policy: {self.reason}"

    @classmethod
    def from_decision(cls, decision: PolicyDecision) -> PolicyDenied:
        return cls(reason=decision.reason or "policy-denied")


def evaluate_generation_policy(
    *,
    mode: GatewayMode,
    consent: bool,
    document_policy: DocumentAiPolicy,
) -> PolicyDecision:
    """Decide whether a generation request may reach an adapter (ADR 0038 D3).

    Order is deliberate: the mode gate first (disabled denies everything), then the user's
    consent, then the document's own policy. The reason names the first failing gate.
    """
    if mode is GatewayMode.DISABLED:
        return PolicyDecision(allowed=False, reason="mode-disabled")
    if not consent:
        return PolicyDecision(allowed=False, reason="consent-missing")
    if document_policy is not DocumentAiPolicy.ALLOWED:
        return PolicyDecision(allowed=False, reason="document-policy")
    return PolicyDecision(allowed=True, reason=None)


@dataclass(frozen=True)
class GenerationRequest:
    """One generation request, with its explicit policy payload (D2)."""

    purpose: str
    prompt: str
    consent: bool
    document_policy: DocumentAiPolicy
    document_id: str | None = None
    prompt_version: str = "v1"
    schema_version: str = "v1"


@dataclass(frozen=True)
class ModelUsage:
    """Provider usage accounting, as reported or estimated."""

    input_tokens: int
    output_tokens: int


@dataclass(frozen=True)
class ModelCallMetadata:
    """Observability metadata — versions, usage, latency, safety. Never prompt content (D6)."""

    purpose: str
    mode: GatewayMode
    adapter: str
    model_version: str | None
    prompt_version: str
    schema_version: str
    usage: ModelUsage | None
    latency_ms: int
    safety_flags: tuple[str, ...] = ()


@dataclass(frozen=True)
class ModelResponse:
    """The generated text plus its structured metadata."""

    text: str
    metadata: ModelCallMetadata


class ModelGateway(Protocol):
    """The single generation boundary every F7 consumer goes through (D2)."""

    def generate(self, request: GenerationRequest) -> ModelResponse:
        """Generate one completion under the policy boundary; raise PolicyDenied when refused."""
        ...
