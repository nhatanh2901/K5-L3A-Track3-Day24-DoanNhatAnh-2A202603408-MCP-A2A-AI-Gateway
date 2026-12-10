# Architecture Record · Day 24 · Track 3

## 1. System overview

`day24 run` passes each input case to `solve_case`. The coordinator gets order and item evidence
through MCP, then gives the payment agent the payment check. Shipment and refund specialists are
assigned when the complaint mentions those topics. The coordinator uses the returned evidence to
select a provisional issue and asks the policy agent for the applicable rule. If delivery dates
disagree between order and shipment evidence, it asks for the `data_sources` policy before
selecting a source. The verifier checks output invariants and emits the final verification event.
The CLI validates the output schema, writes output and trace files, and records run statistics.

```text
input case
   → coordinator
   → order/item agent ─┐
   → payment agent ────┼→ policy agent → verifier → output + trace
   → shipment agent ──┤         ↑
   → refund agent ────┘      MCP gateway
```

All business evidence and policy values come from the case-scoped MCP gateway. The workflow does
not read server-side files and cites only evidence references returned for the current case.

## 2. Agent ownership

| Actor | Input | Responsibility | Tool access | Output/handoff |
| --- | --- | --- | --- | --- |
| Coordinator | Case ID, complaint, referenced order IDs | Assign specialists, combine evidence, choose issue candidate | None | Case evidence and issue candidate to policy agent/verifier |
| Order/item | Referenced order IDs | Check order existence, status, item IDs, prices, freight and seller IDs | `get_order`, `get_order_items` | Order/item evidence to coordinator |
| Payment | Referenced order IDs | Collect payment records for paid, duplicate, split and excess-payment checks | `get_payments` | Payment evidence to coordinator |
| Shipment | Referenced order IDs and delivery-related claim | Compare carrier handoff and delivery dates with order dates | `get_shipment` | Shipment timeline to coordinator |
| Refund | Referenced order IDs and refund-related claim | Check refund state and processing result | `get_refunds` | Refund records to coordinator |
| Policy | Candidate issue or source conflict | Retrieve the relevant business rule; do not infer missing policy values | `get_policy` | Policy evidence and selected rule to coordinator |
| Verifier | Draft output and evidence references | Check reference ownership, refund arithmetic, status consistency and confidence bounds | None | `verification_completed` event; unsafe drafts are downgraded |

The coordinator does not call evidence tools directly. Each specialist is assigned a task before
its calls, emits `tool_result_consumed` only after using an MCP response, and hands its result back
to the coordinator.

## 3. Agent communication

Each task is correlated by `case_id`; tool arguments use only IDs from that case's input or MCP
responses. The coordinator runs the order/item and payment checks for each referenced order.
Shipment and refund agents are assigned only when complaint keywords indicate those topics. Policy
is requested after an issue candidate is derived from evidence. A source conflict triggers one
additional `data_sources` policy request.

Each assignment and handoff has a bounded decision code. Tool calls use `ResilientGateway`, which
limits retries and coalesces identical requests. The workflow has no agent retry loop: after a
gateway error it records the error and degrades the case to `insufficient_evidence`. Trace events
contain observable task codes and evidence references, not prompts or private reasoning.

## 4. Evidence lifecycle

The gateway validates every MCP evidence envelope against the public contract. The workflow stores
the returned `evidence_ref` with its response, emits `tool_result_consumed`, and includes unique
references in the final output. No reference is constructed, copied from another case, or reused
after `day24 run` calls `forget_case`. Missing entities returned with `found=false` are treated as
evidence of absence, not as successful order data.

For differing order and shipment delivery dates, the workflow requests the `data_sources` policy.
It records both source names, the selected source and a resolution code. If the policy cannot
identify a preferred source, the case is downgraded instead of choosing one arbitrarily.

## 5. Failure policy

| Failure | Retry? | Fallback | Trace event/code |
| --- | --- | --- | --- |
| MCP timeout, network failure, 5xx or 429 | Yes: up to 3 attempts with exponential backoff and jitter; 60-second call timeout | `GatewayError`; workflow produces `insufficient_evidence` | Agent handoff with `<TOOL>_UNAVAILABLE`; verifier event |
| Entity not found in source | No; permanent failures are negatively cached | Use `found=false` evidence; if the order itself is absent, mark `insufficient_evidence` | `tool_result_consumed`; verifier event |
| Invalid request or invalid evidence contract | No | Do not use the invalid response; downgrade the case | Agent handoff or CLI error |
| LLM timeout, invalid JSON or provider outage | Not used by this rules-only workflow | No LLM dependency; rules remain deterministic | No LLM event |
| Conflicting source values | No retry; request the `data_sources` policy | Select only the source named by policy; otherwise `insufficient_evidence` | `RESOLVE_SOURCE_CONFLICT`, `SOURCE_POLICY_*` |
| Invalid draft invariant | No | Replace with safe `insufficient_evidence` output | `verification_completed` with the failed invariant code |

Kiểm thử offline: `day24 simulate` và `pytest` (xem `docs/resilience.md`).

Retry phải có giới hạn và idempotent. Không chuyển missing evidence thành dữ liệu phỏng đoán.

## 6. Verification invariants

Before finalization, the verifier checks that output evidence references are unique and belong to
the case's observed MCP responses; refund-line amounts sum to `recommended_refund_brl`; confidence
is in `[0, 1]`; `no_action` does not recommend a refund; and `insufficient_evidence` does not
recommend a refund. The CLI then validates the complete output and trace against the published
schemas. A failed invariant is downgraded to a zero-refund, low-confidence escalation rather than
being silently accepted.

## 7. Reproducibility

The workflow uses Python 3.11 or newer and the dependencies declared in `pyproject.toml`. It is
rules-only and does not require an LLM provider or an external LLM API key. The CLI processes
cases in case-set order; specialist calls within a case are sequential. The MCP retry policy
defaults to 3 attempts, 0.5-second initial backoff with jitter, an 8-second maximum delay and a
60-second call timeout. Every experiment is recorded by `day24 run --note ...` with its workflow
hash and gateway counters. `.env`, including the student-specific MCP key, is local and must not
be committed.
