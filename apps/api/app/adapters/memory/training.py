"""The in-memory `TrainingRepository` (F5-03): hermetic tests mirror the SQL semantics exactly.

Same keys (plan id PK, `(plan_id, day_index)` unique for slots) and the same per-user active-plan
lookup, so a hermetic failure is a real contract failure, not fake-versus-SQL drift.
"""

from __future__ import annotations

from app.domain.training import TrainingPlan, TrainingSlot


class InMemoryTrainingRepository:
    """The whole training store in dictionaries, ordered like the SQL implementation."""

    def __init__(self) -> None:
        self._plans: dict[str, TrainingPlan] = {}
        self._slots: dict[tuple[str, int], TrainingSlot] = {}

    # --- plans ------------------------------------------------------------------------------------

    def save_plan(self, plan: TrainingPlan) -> None:
        self._plans[plan.plan_id] = plan

    def get_plan(self, plan_id: str) -> TrainingPlan | None:
        return self._plans.get(plan_id)

    def active_plan_of(self, *, tenant_id: str, user_id: str) -> TrainingPlan | None:
        for plan in self._plans.values():
            if plan.tenant_id == tenant_id and plan.user_id == user_id and plan.status.value == "active":
                return plan
        return None

    # --- slots ------------------------------------------------------------------------------------

    def save_slot(self, slot: TrainingSlot) -> None:
        self._slots[(slot.plan_id, slot.day_index)] = slot

    def get_slot(self, plan_id: str, day_index: int) -> TrainingSlot | None:
        return self._slots.get((plan_id, day_index))

    def slots_of_plan(self, plan_id: str) -> list[TrainingSlot]:
        return sorted(
            (slot for slot in self._slots.values() if slot.plan_id == plan_id),
            key=lambda slot: slot.day_index,
        )

    def delete_slots_of_plan(self, plan_id: str) -> int:
        keys = [key for key in self._slots if key[0] == plan_id]
        for key in keys:
            del self._slots[key]
        return len(keys)
