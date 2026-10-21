# Runbook: provider failure (alert A4)

**Owner:** API maintainers · **Severity:** warning · **User impact:** AI-assisted features (enrichment, NLP artifacts) degrade or refuse; reading, playback, and assessment still work — the core is model-disabled-safe by design (ADR 0038).

## Symptoms

- Alert A4: ≥ 3 job failures in 10 minutes whose reason indicates a provider or gateway refusal (non-budget).
- Users report enrichment artifacts not appearing, while reading works normally.

## Diagnosis

1. Classify the refusals from `last_error` and audit events: transport failure, authentication with the provider, provider-side outage/429s, or policy refusal from our own gateway (consent, document policy, mode disabled).
2. Check the gateway logs: prompt/schema versions and usage are recorded per dispatch (F7-01); a cluster of identical failures with one provider version points at that provider or that schema.
3. Distinguish provider failure from our own regression: did the failures start with a deploy? The gateway's decision log plus the release timeline answer this.

## Remediation

- Provider outage: nothing to fix locally — jobs fail and dead-letter per policy; when the provider recovers, re-queue the affected work. Enrichment supersession (ADR 0040 D4) makes re-generation safe: prior artifacts stay queryable.
- Gateway policy refusals en masse: check whether consent or document-policy configuration changed. The gateway is the only path to a provider — never bypass it.
- Our regression: roll back the release (F9-03 procedure once it exists); file with the trace.

## Escalation

Provider outage lasting > 1 hour with user-visible degradation: notify operations; consider announcing degraded AI features. Repeated policy refusals with no configuration change: treat as sev-2 (the policy boundary may be misreading inputs).

## Notes

- Cost/budget refusals are NOT this runbook — they are A5 (cost-spikes).
- Redaction applies before dispatch; provider failures never leak document content into logs (the redaction tests pin this).
