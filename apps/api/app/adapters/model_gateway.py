"""The model-gateway adapters (F7-01, ADR 0038 D1/D3-D5, S1/S5).

The service is the policy boundary: it runs the pure policy matrix, then the budget ceiling,
and only then dispatches to an adapter — denial short-circuits, so denied content never reaches
a provider. No real provider ships in this package: cloud/local/hybrid without a configured
adapter refuse honestly. The budget ledger is a per-process daily ceiling (D5 records the
approximation).
"""

from __future__ import annotations

import dataclasses
import time
from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Protocol

from app.domain.ai import (
    GatewayMode,
    GenerationRequest,
    ModelCallMetadata,
    ModelResponse,
    PolicyDenied,
    evaluate_generation_policy,
    redact_prompt,
)


class NoAdapterConfigured(Exception):
    """Raised when an active mode has no adapter wired (D1: honest refusal, no network)."""

    def __init__(self, mode: GatewayMode) -> None:
        super().__init__(f"no model adapter configured for mode '{mode.value}'")


class GenerationAdapter(Protocol):
    """What a provider adapter looks like to the boundary (metadata filled by the service)."""

    name: str
    estimated_cost_usd: float

    def generate(self, request: GenerationRequest) -> ModelResponse: ...


class DisabledModelAdapter:
    """The fully-supported disabled posture: every request gets a typed honest denial (D4)."""

    name = "disabled"
    estimated_cost_usd = 0.0

    def generate(self, request: GenerationRequest) -> ModelResponse:
        raise PolicyDenied(reason="mode-disabled")


class FakeModelAdapter:
    """A deterministic adapter for tests: canned text, recorded purposes, no network."""

    name = "fake"

    def __init__(self, text: str = "respuesta", model_version: str = "fake-1", estimated_cost_usd: float = 0.5) -> None:
        self.text = text
        self.model_version = model_version
        self.estimated_cost_usd = estimated_cost_usd
        self.calls: list[str] = []
        self.prompts: list[str] = []

    def generate(self, request: GenerationRequest) -> ModelResponse:
        self.calls.append(request.purpose)
        self.prompts.append(request.prompt)
        metadata = ModelCallMetadata(
            purpose=request.purpose,
            mode=GatewayMode.CLOUD,  # placeholder: the service composes the final metadata
            adapter=self.name,
            model_version=self.model_version,
            prompt_version=request.prompt_version,
            schema_version=request.schema_version,
            usage=None,
            latency_ms=0,
        )
        return ModelResponse(text=self.text, metadata=metadata)


class BudgetLedger:
    """A per-process daily spend ceiling in USD (ADR 0038 D5)."""

    def __init__(self, daily_budget_usd: float, clock: Callable[[], datetime] | None = None) -> None:
        self.daily_budget_usd = daily_budget_usd
        self._clock = clock or (lambda: datetime.now(UTC))
        self._spend: dict[str, float] = defaultdict(float)

    def _day(self, now: datetime) -> str:
        return now.astimezone(UTC).strftime("%Y-%m-%d")

    def allows(self, now: datetime, estimated_cost_usd: float) -> bool:
        return self.total_spend(now) + estimated_cost_usd <= self.daily_budget_usd

    def record(self, now: datetime, estimated_cost_usd: float) -> None:
        self._spend[self._day(now)] += estimated_cost_usd

    def total_spend(self, now: datetime) -> float:
        return self._spend[self._day(now)]


class ModelGatewayService:
    """The single generation boundary every F7 consumer goes through (ADR 0038 D2/D3)."""

    def __init__(
        self,
        mode: GatewayMode,
        adapter: GenerationAdapter | None,
        budget: BudgetLedger | None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._mode = mode
        self._adapter = adapter
        self._budget = budget
        self._clock = clock or (lambda: datetime.now(UTC))

    def generate(self, request: GenerationRequest) -> ModelResponse:
        decision = evaluate_generation_policy(
            mode=self._mode,
            consent=request.consent,
            document_policy=request.document_policy,
        )
        if not decision.allowed:
            raise PolicyDenied.from_decision(decision)
        if self._adapter is None:
            raise NoAdapterConfigured(self._mode)

        estimated_cost = self._adapter.estimated_cost_usd
        now = self._clock()
        if self._budget is not None and not self._budget.allows(now, estimated_cost):
            raise PolicyDenied(reason="budget-exhausted")

        started = time.perf_counter()
        # Redaction happens at the boundary: adapters never see the raw prompt (ADR 0038 D6).
        dispatch_request = dataclasses.replace(request, prompt=redact_prompt(request.prompt))
        adapter_response = self._adapter.generate(dispatch_request)
        latency_ms = int((time.perf_counter() - started) * 1000)
        if self._budget is not None:
            self._budget.record(now, estimated_cost)

        metadata = ModelCallMetadata(
            purpose=request.purpose,
            mode=self._mode,
            adapter=self._adapter.name,
            model_version=adapter_response.metadata.model_version,
            prompt_version=request.prompt_version,
            schema_version=request.schema_version,
            usage=adapter_response.metadata.usage,
            latency_ms=latency_ms,
        )
        return ModelResponse(text=adapter_response.text, metadata=metadata)
