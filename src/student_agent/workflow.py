from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from . import OUTPUT_SCHEMA_VERSION
from .fallback import insufficient_evidence_output
from .resilience import ResilientGateway
from .trace import TraceWriter

PAYMENT_RULES = {
    "canceled_order_paid": ("refund", "canceled_or_unavailable_after_payment"),
    "unavailable_order_paid": ("refund", "canceled_or_unavailable_after_payment"),
    "duplicate_charge": ("payments", "duplicate_capture"),
    "payment_mismatch": ("payments", "overcharge"),
    "valid_split_payment": ("payments", "split_payment"),
}

# The published policies specify refund amounts. These roles identify who handles
# the resolution when the policy supplies no party identifier.
PAYMENT_PARTIES = {
    "canceled_order_paid": "platform",
    "unavailable_order_paid": "platform",
    "duplicate_charge": "payment_provider",
    "payment_mismatch": "platform",
}


def _cents(amount: int | float) -> int:
    return int((Decimal(str(amount)) * 100).to_integral_value(rounding=ROUND_HALF_UP))


@dataclass
class PaymentFinding:
    issue: str
    refunds: list[tuple[str, int]]  # entity ID and amount in BRL cents


def _review_payments(
    order_id: str,
    order_status: str,
    items: list[dict[str, Any]],
    captures: dict[str, dict[str, Any]],
) -> PaymentFinding | None:
    captured_total = sum(_cents(payment["payment_value"]) for payment in captures.values())
    if captured_total == 0:
        return None

    if order_status in {"canceled", "unavailable"}:
        return PaymentFinding(f"{order_status}_order_paid", [(order_id, captured_total)])

    duplicates = []
    seen = set()
    # Keep the earliest capture in each authorization-and-amount group.
    for reference, payment in sorted(
        captures.items(), key=lambda row: row[1].get("captured_at") or ""
    ):
        amount = _cents(payment["payment_value"])
        authorization = payment.get("authorization_id")
        if not authorization:
            continue
        key = (authorization, amount)
        if key in seen:
            duplicates.append((reference, amount))
        seen.add(key)
    if duplicates:
        return PaymentFinding("duplicate_charge", duplicates)

    if not items:
        return None
    order_total = sum(_cents(item["price"]) + _cents(item["freight_value"]) for item in items)
    if captured_total > order_total:
        return PaymentFinding("payment_mismatch", [(order_id, captured_total - order_total)])
    if captured_total == order_total and len(captures) > 1:
        return PaymentFinding("valid_split_payment", [])
    return None


async def solve_case(
    case: dict[str, Any], gateway: ResilientGateway, trace: TraceWriter
) -> dict[str, Any]:
    """Coordinate the order, payment and payment-policy checks."""
    case_id = case["case_id"]
    evidence_refs: list[str] = []

    def assign(agent: str, code: str) -> None:
        trace.emit(case_id=case_id, event_type="task_assigned", actor="coordinator",
                   target=agent, decision_code=code)

    def handoff(agent: str, code: str, refs: list[str]) -> None:
        trace.emit(case_id=case_id, event_type="handoff", actor=agent, target="coordinator",
                   decision_code=code, evidence_refs=refs)

    async def read(agent: str, tool: str, **args: str) -> dict[str, Any]:
        evidence = await gateway.call(tool, case_id=case_id, **args)
        ref = evidence["evidence_ref"]
        trace.emit(case_id=case_id, event_type="tool_result_consumed", actor=agent,
                   tool_name=tool, evidence_refs=[ref])
        evidence_refs.append(ref)
        return evidence["data"]

    def unresolved(reason: str) -> dict[str, Any]:
        return insufficient_evidence_output(case_id, reason=reason, evidence_refs=evidence_refs)

    order_ids = case["referenced_order_ids"]
    if not order_ids:
        return unresolved("ORDER_REFERENCE_MISSING")
    order_id = order_ids[0]

    assign("order-agent", "LOOKUP_ORDER")
    order = await read("order-agent", "get_order", order_id=order_id)
    if order.get("found") is False:
        handoff("order-agent", "ORDER_NOT_FOUND", evidence_refs[:])
        return unresolved("ORDER_NOT_FOUND")

    # The complaint directs work to a specialist. It supplies no payment facts.
    message = case["customer_message"].casefold()
    if any(phrase in message for phrase in (
        "promised date", "days late", "week late", "never received order",
    )):
        handoff("order-agent", "SHIPMENT_REVIEW_NEEDED", evidence_refs[:])
        return unresolved("SHIPMENT_REVIEW_NEEDED")
    if any(phrase in message for phrase in (
        "where is the refund", "haven't received my refund",
    )):
        handoff("order-agent", "REFUND_STATUS_REVIEW_NEEDED", evidence_refs[:])
        return unresolved("REFUND_STATUS_REVIEW_NEEDED")

    items = (await read("order-agent", "get_order_items", order_id=order_id))["items"]
    handoff("order-agent", "ORDER_CHECKED", evidence_refs[:])

    assign("payment-agent", "CHECK_CAPTURES")
    payments = await read("payment-agent", "get_payments", order_id=order_id)
    captures = {
        payment["payment_reference"]: payment
        for payment in payments["payments"]
        if payment["status"] == "captured" and _cents(payment["payment_value"]) > 0
    }
    finding = _review_payments(order_id, order["order_status"], items, captures)
    handoff("payment-agent", finding.issue.upper() if finding else "PAYMENT_UNRESOLVED",
            evidence_refs[-1:])
    if finding is None:
        return unresolved("PAYMENT_UNRESOLVED")

    topic, rule = PAYMENT_RULES[finding.issue]
    assign("policy-agent", "CHECK_PAYMENT_POLICY")
    policy = await read("policy-agent", "get_policy", topic=topic)
    refund_entity_supported = topic != "refund" or policy.get("refund_line_entity") == "order_id"
    if not policy.get(rule) or not refund_entity_supported:
        handoff("policy-agent", "PAYMENT_POLICY_UNRESOLVED", evidence_refs[-1:])
        return unresolved("PAYMENT_POLICY_UNRESOLVED")
    handoff("policy-agent", rule.upper(), evidence_refs[-1:])

    action_required = bool(finding.refunds)
    total_refund = sum(amount for _, amount in finding.refunds)
    # The schema allows ten refund lines. Use one order-level line if more are needed.
    refunds = finding.refunds if len(finding.refunds) <= 10 else [(order_id, total_refund)]
    return {
        "schema_version": OUTPUT_SCHEMA_VERSION,
        "case_id": case_id,
        "assessment": {
            "primary_issue": finding.issue,
            "case_status": "action_required" if action_required else "no_action",
            "confidence": 0.95,
        },
        "affected_entities": {
            "order_ids": [order["order_id"]],
            "item_ids": list(dict.fromkeys(item["item_id"] for item in items))[:20],
            "seller_ids": list(dict.fromkeys(item["seller_id"] for item in items))[:20],
            "payment_references": list(captures)[:20],
            "shipment_ids": [],
        },
        "root_cause_analysis": {
            "ranked_causes": [{"cause_code": finding.issue.upper(), "rank": 1}],
            "responsible_parties": (
                [{"party_type": PAYMENT_PARTIES[finding.issue], "party_id": None}]
                if action_required else []
            ),
        },
        "evidence_refs": evidence_refs,
        "data_conflicts": [],
        "financial_resolution": {
            "currency": "BRL",
            "recommended_refund_brl": total_refund / 100,
            "refund_lines": [
                {"reason_code": rule.upper(), "amount_brl": amount / 100, "entity_id": entity_id}
                for entity_id, amount in refunds
            ],
        },
        "resolution_actions": ["ISSUE_REFUND"] if action_required else [],
    }
