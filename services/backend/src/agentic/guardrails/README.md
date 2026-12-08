# src/agentic/guardrails/ — Output Guardrails

Verified against the code on 2026-09-23.

## Purpose

`OutputGuardrailService.review()` is the last content check on an
aggregated response: harmful content first, then PII detection/redaction.
It runs once per regenerate attempt in `AIOrchestrator.handle()`/`stream()`
and once in `resume()`.

| File | Class | Role |
|---|---|---|
| `service.py` | `OutputGuardrailService` | Orchestrates the two checks, returns `GuardrailReviewResult` |
| `harmful_content.py` | `HarmfulContentJudge` | LLM judge (cached, temperature 0.0, `JUDGE_MODEL`). The reviewed text is placed inside `<response_under_review>` tags (any such tag inside the text is escaped) and the judge is told to treat it only as data. Fails closed: if the judge call raises (provider error, timeout, connection error) or its verdict can't be parsed, the result is harmful with category `judge_unavailable` |
| `pii.py` | `PresidioPIIDetector` | Presidio + spaCy (`GUARDRAIL_SPACY_MODEL`, default `en_core_web_sm`) with custom `IN_PAN`/`IN_AADHAAR` recognizers; structured IDs always REDACTED; contact/named-entity PII FLAGGED when it appears verbatim in the evidence, else REDACTED; on answers, person/organization/location detections inside a `GUARDRAIL_PII_ALLOWLIST` match (public legal and institutional names) are kept, and only ORGANIZATION/LOCATION can be dropped from `GUARDRAIL_PII_ENTITIES` |
| `schemas.py` | `GuardrailActionEnum` (NONE/FLAGGED/REDACTED/BLOCKED), `PIIDetection`, `HarmfulContentResult`, `GuardrailReviewResult` | |

Settings: `config/guardrails.py` (`GUARDRAIL_MAX_REGENERATE_ATTEMPTS=1`,
i.e. two attempts in total). Wiring: `wiring/factories/guardrails.py`.

## Flow

```mermaid
flowchart TD
    IN["review(content, evidence_text)<br/>content = aggregated response text"] --> H["HarmfulContentJudge.evaluate()<br/>LLM judge on escaped, delimited text"]
    H -->|harmful| B["BLOCKED<br/>(orchestrator regenerates once, then fixed refusal)"]
    H -->|"judge call fails or times out,<br/>or verdict unparsable"| B
    H -->|not harmful| P["PresidioPIIDetector.review()<br/>in a worker thread"]
    P --> M{"detection category"}
    M -->|none| N[NONE]
    M -->|"STRUCTURED_ID<br/>(PAN, Aadhaar, card, IBAN, bank a/c, IP, crypto)"| RD["REDACTED"]
    M -->|"CONTACT or NAMED_ENTITY,<br/>exact string present in evidence_text"| FL["FLAGGED<br/>(kept, logged)"]
    M -->|"CONTACT or NAMED_ENTITY,<br/>not in evidence"| RD
```

The final action is the highest severity across detections. Any action
other than NONE is written to the compliance log by the orchestrator.

---

Known architecture and security gaps are tracked privately by the maintainers.
