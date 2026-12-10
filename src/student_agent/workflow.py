from __future__ import annotations

import re
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from . import OUTPUT_SCHEMA_VERSION
from .fallback import insufficient_evidence_output
from .resilience import GatewayError, ResilientGateway
from .trace import TraceWriter

_DATE_FORMATS = ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d")
_PAYMENT_WORDS = re.compile(r"\b(charge|charged|payment|paid|pay|billing|bill|money|refund)\b")
_SHIPMENT_WORDS = re.compile(
    r"\b(deliver|delivery|delivered|late|delay|delayed|shipping|shipment|arriv|arrived|"
    r"package|promised|receive|received|never)\b"
)
_REFUND_WORDS = re.compile(r"\b(refund|reimburse|reimbursed|reimbursement)\b")


def _as_rows(value: Any) -> list[dict[str, Any]]:
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def _amount(value: Any) -> Decimal:
    try:
        return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("0.00")


def _date(value: Any) -> date | None:
    if not isinstance(value, str) or not value.strip():
        return None
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(value[:19], fmt).date()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).date()
    except ValueError:
        return None


def _captured_payments(data: dict[str, Any]) -> list[dict[str, Any]]:
    rows = _as_rows(data.get("payments"))
    return [
        row for row in rows
        if str(row.get("status", "captured")).lower()
        in {"captured", "paid", "approved", "success", "succeeded"}
    ]


def _clean_code(value: str) -> str:
    code = re.sub(r"[^A-Z0-9_]+", "_", value.upper()).strip("_")
    if not code or not code[0].isalpha():
        code = "E_" + code
    return code[:80].ljust(3, "_")


def _flatten_policy(value: Any, prefix: str = "") -> dict[str, Any]:
    flattened: dict[str, Any] = {}
    if isinstance(value, dict):
        for key, child in value.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            flattened[path.lower().replace("-", "_")] = child
            flattened.update(_flatten_policy(child, path))
    return flattened


def _policy_value(policy: dict[str, Any], issue: str) -> Any:
    aliases = {
        "canceled_order_paid": ("canceled_or_unavailable_after_payment", "canceled_order_paid"),
        "unavailable_order_paid": (
            "canceled_or_unavailable_after_payment", "unavailable_order_paid"
        ),
        "duplicate_charge": ("duplicate_capture", "duplicate_charge"),
        "payment_mismatch": ("payment_mismatch", "overcharge"),
        "valid_split_payment": ("valid_split_payment", "split_payment"),
        "late_delivery_seller": ("compensation", "late_delivery_seller", "seller_late_handover"),
        "late_delivery_logistics": ("compensation", "late_delivery_logistics", "logistics_delay"),
        "refund_pending": ("pending_within_sla", "refund_pending", "pending_refund"),
        "refund_failed": ("refund_failed", "failed_refund"),
        "unsupported_claim": ("unsupported_claim",),
    }
    flattened = _flatten_policy(policy)
    for alias in aliases.get(issue, (issue,)):
        for key, value in flattened.items():
            if key.rsplit(".", 1)[-1] == alias:
                return value
    return None


def _policy_action(value: Any) -> str | None:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for key in ("action", "resolution", "decision", "rule", "outcome"):
            candidate = value.get(key)
            if isinstance(candidate, str):
                return candidate
    return None


def _preferred_source(policy: dict[str, Any], field: str) -> str | None:
    for key, value in _flatten_policy(policy).items():
        if field not in key or not isinstance(value, str):
            continue
        normalized = value.lower()
        if "shipment" in normalized:
            return "shipment"
        if "order" in normalized:
            return "order"
    return None


def _refund_amount(
    issue: str,
    action: str,
    payments: list[dict[str, Any]],
    item_total: Decimal,
    items: list[dict[str, Any]],
    refunds: list[dict[str, Any]],
) -> Decimal:
    total_paid = sum((_amount(row.get("payment_value")) for row in payments), Decimal("0"))
    normalized = action.lower()
    if issue == "refund_failed":
        return sum((_amount(row.get("amount")) for row in refunds), Decimal("0"))
    if issue.startswith("late_delivery"):
        return sum((_amount(row.get("freight_value")) for row in items), Decimal("0"))
    if "full" in normalized:
        return total_paid
    if "excess" in normalized or "overcharge" in normalized or "difference" in normalized:
        return max(Decimal("0"), total_paid - item_total)
    if "duplicate" in normalized:
        seen: set[tuple[str, Decimal]] = set()
        duplicate_total = Decimal("0")
        for row in payments:
            auth = str(row.get("authorization_id", ""))
            amount = _amount(row.get("payment_value"))
            if auth and (auth, amount) in seen:
                duplicate_total += amount
            else:
                seen.add((auth, amount))
        return duplicate_total
    return Decimal("0.00")


def _responsible(
    issue: str,
    items: list[dict[str, Any]] | None = None,
    shipments: list[dict[str, Any]] | None = None,
) -> tuple[str, str | None]:
    if issue == "late_delivery_seller":
        seller_id = next(
            (str(item["seller_id"]) for item in (items or []) if item.get("seller_id")), None
        )
        return "seller", seller_id
    if issue == "late_delivery_logistics":
        carrier_id = next(
            (str(shipment["carrier_id"]) for shipment in (shipments or [])
             if shipment.get("carrier_id")), None
        )
        return "logistics_provider", carrier_id
    if issue == "refund_failed":
        return "payment_provider", None
    if issue in {"canceled_order_paid", "unavailable_order_paid", "payment_mismatch"}:
        return "platform", None
    return "unknown", None


def _refund_entity_id(
    issue: str,
    policy: dict[str, Any],
    order_id: str,
    payments: list[dict[str, Any]],
    refunds: list[dict[str, Any]],
) -> str:
    if policy.get("refund_line_entity") == "order_id" or issue.startswith("late_delivery"):
        return order_id
    if issue == "refund_failed" and refunds and refunds[0].get("refund_id"):
        return str(refunds[0]["refund_id"])
    if issue == "duplicate_charge":
        seen: set[tuple[str, Decimal]] = set()
        for payment in payments:
            auth = str(payment.get("authorization_id", ""))
            amount = _amount(payment.get("payment_value"))
            if auth and (auth, amount) in seen and payment.get("payment_reference"):
                return str(payment["payment_reference"])
            seen.add((auth, amount))
    return next(
        (str(payment["payment_reference"]) for payment in payments
         if payment.get("payment_reference")),
        order_id,
    )


def _verification_error(output: dict[str, Any], known_refs: set[str]) -> str | None:
    output_refs = output.get("evidence_refs", [])
    if len(output_refs) != len(set(output_refs)) or not set(output_refs) <= known_refs:
        return "EVIDENCE_OWNERSHIP"
    financial = output.get("financial_resolution", {})
    lines = financial.get("refund_lines", [])
    line_total = sum((_amount(line.get("amount_brl")) for line in lines), Decimal("0"))
    recommended = _amount(financial.get("recommended_refund_brl"))
    if line_total != recommended:
        return "REFUND_TOTAL_MISMATCH"
    assessment = output.get("assessment", {})
    if not 0 <= assessment.get("confidence", -1) <= 1:
        return "CONFIDENCE_OUT_OF_RANGE"
    if assessment.get("case_status") == "no_action" and recommended != 0:
        return "NO_ACTION_WITH_REFUND"
    if assessment.get("primary_issue") == "insufficient_evidence" and recommended != 0:
        return "INSUFFICIENT_EVIDENCE_WITH_REFUND"
    return None


async def solve_case(
    case: dict[str, Any], gateway: ResilientGateway, trace: TraceWriter
) -> dict[str, Any]:
    case_id = str(case["case_id"])
    refs: list[str] = []
    errors: list[str] = []
    order_ids = list(dict.fromkeys(
        str(value) for value in case.get("referenced_order_ids", []) if value
    ))[:20]

    def assign(agent: str, decision: str) -> None:
        trace.emit(
            case_id=case_id, event_type="task_assigned", actor="coordinator",
            target=agent, decision_code=decision,
        )

    def handoff(agent: str, decision: str) -> None:
        trace.emit(
            case_id=case_id, event_type="handoff", actor=agent,
            target="coordinator", decision_code=decision,
        )

    async def lookup(
        agent: str, tool: str, **arguments: str
    ) -> dict[str, Any] | None:
        try:
            result = await gateway.call(tool, case_id=case_id, **arguments)
        except GatewayError as exc:
            errors.append(f"{tool}:{exc.kind}")
            handoff(agent, f"{tool.upper()}_UNAVAILABLE")
            return None
        ref = result["evidence_ref"]
        refs.append(ref)
        trace.emit(
            case_id=case_id, event_type="tool_result_consumed", actor=agent,
            tool_name=tool, evidence_refs=[ref],
        )
        return result["data"]

    if not order_ids:
        output = insufficient_evidence_output(case_id, reason="NO_REFERENCED_ORDER")
        trace.emit(
            case_id=case_id, event_type="verification_completed", actor="verifier",
            decision_code="INSUFFICIENT_EVIDENCE",
        )
        return output

    orders: list[dict[str, Any]] = []
    order_by_id: dict[str, dict[str, Any]] = {}
    items_by_order: dict[str, list[dict[str, Any]]] = {}
    payments_by_order: dict[str, list[dict[str, Any]]] = {}
    shipments: list[dict[str, Any]] = []
    refunds: list[dict[str, Any]] = []
    all_items: list[dict[str, Any]] = []
    all_payments: list[dict[str, Any]] = []
    message = str(case.get("customer_message", "")).lower()
    wants_shipment = bool(_SHIPMENT_WORDS.search(message))
    wants_refund = bool(_REFUND_WORDS.search(message))

    assign("order-agent", "LOOKUP_ORDER_AND_ITEMS")
    for order_id in order_ids:
        order = await lookup("order-agent", "get_order", order_id=order_id)
        if order is not None:
            orders.append(order)
            order_by_id[order_id] = order
        items_data = await lookup("order-agent", "get_order_items", order_id=order_id)
        items_by_order[order_id] = _as_rows((items_data or {}).get("items"))
    handoff("order-agent", "ORDER_AND_ITEMS_READY")

    assign("payment-agent", "CHECK_CAPTURED_PAYMENTS")
    for order_id in order_ids:
        payment_data = await lookup("payment-agent", "get_payments", order_id=order_id)
        payments_by_order[order_id] = _as_rows((payment_data or {}).get("payments"))
    handoff("payment-agent", "PAYMENT_RECORDS_READY")

    if wants_shipment:
        assign("shipment-agent", "VERIFY_DELIVERY_TIMELINE")
        for order_id in order_ids:
            shipment = await lookup("shipment-agent", "get_shipment", order_id=order_id)
            if shipment is not None:
                shipments.append(shipment)
        handoff("shipment-agent", "SHIPMENT_RECORDS_READY")

    if wants_refund:
        assign("refund-agent", "CHECK_REFUND_STATUS")
        for order_id in order_ids:
            refund_data = await lookup("refund-agent", "get_refunds", order_id=order_id)
            refunds.extend(_as_rows((refund_data or {}).get("refunds")))
        handoff("refund-agent", "REFUND_RECORDS_READY")

    source_choices: dict[str, str] = {}
    source_conflict_unresolved = False
    conflicts: list[dict[str, Any]] = []
    if wants_shipment:
        shipment_by_id = {
            str(shipment.get("order_id", "")): shipment for shipment in shipments
        }
        conflicting_ids = [
            order_id for order_id, order in order_by_id.items()
            if order.get("order_delivered_customer_date")
            and shipment_by_id.get(order_id, {}).get("delivered_at")
            and order["order_delivered_customer_date"]
            != shipment_by_id[order_id]["delivered_at"]
        ]
        if conflicting_ids:
            assign("policy-agent", "RESOLVE_SOURCE_CONFLICT")
            source_policy = await lookup("policy-agent", "get_policy", topic="data_sources")
            handoff(
                "policy-agent",
                "SOURCE_POLICY_LOADED"
                if source_policy is not None
                else "SOURCE_POLICY_UNAVAILABLE",
            )
            for order_id in conflicting_ids:
                preferred = _preferred_source(source_policy or {}, "delivery_date")
                if preferred is None:
                    source_conflict_unresolved = True
                else:
                    source_choices[order_id] = preferred
                conflicts.append({
                    "field": "delivered_at",
                    "sources": ["order.order_delivered_customer_date", "shipment.delivered_at"],
                    "selected_source": (
                        f"{preferred}.delivered_at" if preferred else None
                    ),
                    "resolution_code": (
                        "SOURCE_POLICY_ORDER" if preferred == "order"
                        else "SOURCE_POLICY_SHIPMENT" if preferred == "shipment"
                        else "SOURCE_POLICY_UNRESOLVED"
                    ),
                })

    issue: str | None = None
    cause = "INSUFFICIENT_EVIDENCE"
    case_status = "needs_investigation"
    confidence = 0.2
    refund_total = Decimal("0.00")
    refund_lines: list[dict[str, Any]] = []
    actions = ["ESCALATE_TO_MANUAL_REVIEW"]
    responsible_type, responsible_id = _responsible("insufficient_evidence")

    if (
        not orders
        or any(order.get("found") is False for order in orders)
        or errors
        or source_conflict_unresolved
    ):
        issue = "insufficient_evidence"
    else:
        primary_order = orders[0]
        primary_id = order_ids[0]
        order_status = str(primary_order.get("order_status", "")).lower()
        all_payments = [
            payment for rows in payments_by_order.values()
            for payment in _captured_payments({"payments": rows})
        ]
        all_items = [item for rows in items_by_order.values() for item in rows]
        item_total = sum(
            (_amount(item.get("price")) + _amount(item.get("freight_value")) for item in all_items),
            Decimal("0"),
        )
        paid_total = sum(
            (_amount(payment.get("payment_value")) for payment in all_payments), Decimal("0")
        )

        if wants_refund:
            statuses = {str(refund.get("status", "")).lower() for refund in refunds}
            if statuses.intersection({"failed", "error", "rejected"}):
                issue = "refund_failed"
            elif statuses.intersection({"pending", "processing", "in_progress"}):
                issue = "refund_pending"

        if issue is None and order_status in {"canceled", "cancelled"} and paid_total > 0:
            issue = "canceled_order_paid"
        elif (
            issue is None
            and order_status in {"unavailable", "unavailable_order"}
            and paid_total > 0
        ):
            issue = "unavailable_order_paid"
        elif issue is None:
            duplicate = False
            seen: set[tuple[str, Decimal]] = set()
            for payment in all_payments:
                authorization = str(payment.get("authorization_id", ""))
                amount = _amount(payment.get("payment_value"))
                if authorization and (authorization, amount) in seen:
                    duplicate = True
                else:
                    seen.add((authorization, amount))
            if duplicate:
                issue = "duplicate_charge"
            elif paid_total > item_total + Decimal("0.01") and item_total > 0:
                issue = "payment_mismatch"
            elif len(all_payments) > 1 and paid_total <= item_total + Decimal("0.01"):
                issue = "valid_split_payment"

        if issue is None and wants_shipment:
            primary_shipment = shipments[0] if shipments else {}
            if not primary_shipment or primary_shipment.get("found") is False:
                issue = "insufficient_evidence"
            else:
                selected_source = source_choices.get(primary_id)
                delivered_value = (
                    primary_order.get("order_delivered_customer_date")
                    if selected_source == "order"
                    else primary_shipment.get("delivered_at")
                )
                delivered = _date(delivered_value)
                estimated = _date(
                    primary_shipment.get("estimated_delivery_date")
                    or primary_order.get("order_estimated_delivery_date")
                )
                if delivered is not None and estimated is not None and delivered > estimated:
                    limit = _date(primary_shipment.get("shipping_limit_date")) or max(
                        (
                            _date(item.get("shipping_limit_date"))
                            for item in all_items if item.get("shipping_limit_date")
                        ),
                        default=None,
                    )
                    handed = _date(primary_shipment.get("handed_to_carrier_at"))
                    issue = (
                        "late_delivery_seller"
                        if limit is not None and handed is not None and handed > limit
                        else "late_delivery_logistics"
                    )
                elif delivered is not None and estimated is not None and delivered <= estimated:
                    issue = "unsupported_claim"

        if issue is None and (wants_refund or wants_shipment or _PAYMENT_WORDS.search(message)):
            issue = "unsupported_claim"

        if issue is not None and issue != "insufficient_evidence":
            topic = (
                "late_delivery"
                if issue.startswith("late_delivery") or (
                    issue == "unsupported_claim" and wants_shipment
                )
                else "payments"
                if issue == "unsupported_claim"
                else "refund_sla"
                if issue.startswith("refund_")
                else "refund"
                if issue in {"canceled_order_paid", "unavailable_order_paid"}
                else "payments"
            )
            assign("policy-agent", f"LOAD_{topic.upper()}_POLICY")
            policy_data = await lookup("policy-agent", "get_policy", topic=topic)
            handoff(
                "policy-agent",
                "POLICY_LOADED" if policy_data is not None else "POLICY_UNAVAILABLE",
            )
            if policy_data is None:
                errors.append("policy:unavailable")
                issue = "insufficient_evidence"
            else:
                policy_rule = _policy_value(policy_data, issue)
                action = _policy_action(policy_rule)
                if issue == "unsupported_claim":
                    action = action or "no_action"
                    policy_rule = policy_data
                if policy_rule is None:
                    issue = "insufficient_evidence"
                else:
                    confidence = 0.95
                    cause = _clean_code(action or issue)
                    responsible_type, responsible_id = _responsible(
                        issue, all_items, shipments
                    )
                    if issue in {
                        "canceled_order_paid", "unavailable_order_paid",
                        "payment_mismatch", "duplicate_charge",
                        "refund_failed", "late_delivery_seller", "late_delivery_logistics",
                    } and action:
                        refund_total = _refund_amount(
                            issue, action, all_payments, item_total, all_items, refunds
                        )
                    if refund_total > 0:
                        entity_id = _refund_entity_id(
                            issue, policy_data, primary_id, all_payments, refunds
                        )
                        refund_lines = [{
                            "reason_code": _clean_code(action or issue),
                            "amount_brl": float(refund_total),
                            "entity_id": entity_id,
                        }]
                        case_status = "action_required"
                        actions = [_clean_code(action)]
                    elif issue in {"unsupported_claim", "valid_split_payment", "refund_pending"}:
                        case_status = "no_action"
                        actions = [
                            _clean_code(action)
                            if issue == "refund_pending" and action
                            else "NO_ACTION"
                        ]
                    else:
                        case_status = "action_required"
                        actions = [_clean_code(action or issue)]

    if issue is None or issue == "insufficient_evidence":
        issue = "insufficient_evidence"
        case_status = "needs_investigation"
        confidence = 0.2
        cause = _clean_code(";".join(errors) or "INSUFFICIENT_EVIDENCE")
        responsible_type, responsible_id = _responsible(issue)
        refund_total = Decimal("0.00")
        refund_lines = []
        actions = ["ESCALATE_TO_MANUAL_REVIEW"]

    order_entities = [
        str(row.get("order_id")) for row in orders if row.get("order_id")
    ] or order_ids
    item_entities = (
        [str(item["item_id"]) for item in all_items if item.get("item_id")] if orders else []
    )
    seller_entities = list(dict.fromkeys(
        str(item["seller_id"]) for item in all_items if item.get("seller_id")
    )) if orders else []
    payment_entities = list(dict.fromkeys(
        str(payment["payment_reference"])
        for payment in all_payments if payment.get("payment_reference")
    )) if orders else []
    shipment_entities = [
        str(shipment["shipment_id"]) for shipment in shipments if shipment.get("shipment_id")
    ]
    refs = list(dict.fromkeys(refs))[:30]
    output = {
        "schema_version": OUTPUT_SCHEMA_VERSION,
        "case_id": case_id,
        "assessment": {
            "primary_issue": issue,
            "case_status": case_status,
            "confidence": confidence,
        },
        "affected_entities": {
            "order_ids": list(dict.fromkeys(order_entities))[:20],
            "item_ids": list(dict.fromkeys(item_entities))[:20],
            "seller_ids": seller_entities[:20],
            "payment_references": payment_entities[:20],
            "shipment_ids": list(dict.fromkeys(shipment_entities))[:20],
        },
        "root_cause_analysis": {
            "ranked_causes": [{"cause_code": cause, "rank": 1}],
            "responsible_parties": [{
                "party_type": responsible_type, "party_id": responsible_id,
            }],
        },
        "evidence_refs": refs,
        "data_conflicts": conflicts,
        "financial_resolution": {
            "currency": "BRL",
            "recommended_refund_brl": float(refund_total),
            "refund_lines": refund_lines,
        },
        "resolution_actions": actions,
    }
    verification_error = _verification_error(output, set(refs))
    if verification_error is not None:
        output = insufficient_evidence_output(
            case_id, reason=verification_error, evidence_refs=refs
        )
    trace.emit(
        case_id=case_id, event_type="verification_completed", actor="verifier",
        decision_code=verification_error or ("PASS" if refs else "INSUFFICIENT_EVIDENCE"),
        evidence_refs=refs,
    )
    return output
