# Runbook: cost spikes (alert A5)

**Owner:** operations (owner role; the gateway is code-owned by API maintainers) · **Severity:** warning · **User impact:** AI features may refuse until the budget period resets; reading never depends on spend.

## Symptoms

- Alert A5: ≥ 5 budget denials in 24 hours, or daily gateway budget consumed past 80% before midday.
- Users report enrichment refusing with a budget-class reason while other features work.

## Diagnosis

1. Confirm the class from gateway logs: budget denials are typed (ADR 0038) — distinguish the daily ceiling from per-run budgets.
2. Attribute the spend: gateway logs carry model, prompt/schema versions, usage, and latency per dispatch (F7-01). Identify which tenants/documents/documents-shapes consumed the budget.
3. Rule out abuse vs. growth: a spike right after a tenant onboarded a large library is growth; spend without corresponding legitimate work is abuse or a loop — check for repeated re-enrichment of the same documents (supersession churn).

## Remediation

- Legitimate growth: the daily budget ceiling is a setting (ADR 0038); raising it is a product decision with the operator, not an on-call action.
- Supersession churn (same documents re-enriched repeatedly): find the trigger — a worker retry loop or a client re-enqueueing. Fix the loop; regenerate manually if needed.
- Abuse: rate-limit pressure (A8) and tenant-level review; the gateway's consent and policy boundary still applies to every dispatch regardless of budget.

## Escalation

Budget exhausted before midday two days in a row, or spend attributed to a loop you cannot stop: escalate to operations and the product owner with the attribution table from the gateway logs.

## Notes

- The gateway is the only dispatch path and the only place budgets are enforced (ADR 0038 D-budgets); the tests pin the ceiling behavior.
- Do not "temporarily disable budgets" as a remedy — the budget gate is the cost-abuse control (threat model T11).
