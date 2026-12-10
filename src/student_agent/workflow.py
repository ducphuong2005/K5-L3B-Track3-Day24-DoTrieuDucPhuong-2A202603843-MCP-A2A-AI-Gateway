from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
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


def _timestamp(value: str | None) -> datetime | None:
    if not value:
        return None
    date = datetime.fromisoformat(value)
    return date if date.tzinfo else date.replace(tzinfo=UTC)


def _verification_failure(
    output: dict[str, Any], evidence: dict[str, dict[str, Any]]
) -> str | None:
    refs = output["evidence_refs"]
    if len(refs) != len(set(refs)) or not set(refs) <= evidence.keys():
        return "INVALID_EVIDENCE_REFS"

    assessment = output["assessment"]
    issue = assessment["primary_issue"]
    confidence = assessment["confidence"]
    status = assessment["case_status"]
    financial = output["financial_resolution"]
    lines = financial["refund_lines"]
    total = _cents(financial["recommended_refund_brl"])
    if total != sum(_cents(line["amount_brl"]) for line in lines):
        return "REFUND_TOTAL_MISMATCH"
    if status == "action_required" and not output["resolution_actions"]:
        return "MISSING_RESOLUTION_ACTION"
    if status != "action_required" and (total or lines):
        return "UNEXPECTED_REFUND"
    if not 0 <= confidence <= 1:
        return "INVALID_CONFIDENCE"
    if issue == "insufficient_evidence":
        if confidence > 0.3 or status != "needs_investigation":
            return "INSUFFICIENT_EVIDENCE_OVERSTATED"
    elif not refs:
        return "MISSING_SUPPORTING_EVIDENCE"

    known: dict[str, set[str]] = {
        "order_ids": set(), "item_ids": set(), "seller_ids": set(),
        "payment_references": set(), "shipment_ids": set(),
    }
    refund_ids: set[str] = set()
    for ref in refs:
        record = evidence[ref]
        data = record["data"]
        if data.get("found") is False:
            continue
        if record["domain"] == "order":
            known["order_ids"].add(data["order_id"])
        elif record["domain"] == "item":
            known["item_ids"].update(item["item_id"] for item in data["items"])
            known["seller_ids"].update(item["seller_id"] for item in data["items"])
        elif record["domain"] == "payment":
            known["payment_references"].update(p["payment_reference"] for p in data["payments"])
        elif record["domain"] == "shipment":
            known["shipment_ids"].add(data["shipment_id"])
        elif record["domain"] == "refund":
            refund_ids.update(refund["refund_id"] for refund in data["refunds"])
    if any(not set(ids) <= known[field] for field, ids in output["affected_entities"].items()):
        return "AFFECTED_ENTITY_WITHOUT_EVIDENCE"
    refund_entities = known["order_ids"] | known["payment_references"] | refund_ids
    if any(line["entity_id"] not in refund_entities for line in lines):
        return "REFUND_ENTITY_WITHOUT_EVIDENCE"
    return None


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
    """Route a complaint, resolve it from MCP evidence, and verify the draft."""
    case_id = case["case_id"]
    evidence: dict[str, dict[str, Any]] = {}
    entities: dict[str, list[str]] = {
        "order_ids": [], "item_ids": [], "seller_ids": [],
        "payment_references": [], "shipment_ids": [],
    }
    conflicts: list[dict[str, Any]] = []

    def assign(agent: str, code: str) -> None:
        trace.emit(case_id=case_id, event_type="task_assigned", actor="coordinator",
                   target=agent, decision_code=code)

    def handoff(agent: str, code: str, refs: list[str]) -> None:
        trace.emit(case_id=case_id, event_type="handoff", actor=agent, target="coordinator",
                   decision_code=code, evidence_refs=refs)

    async def read(agent: str, tool: str, **args: str) -> dict[str, Any]:
        record = await gateway.call(tool, case_id=case_id, **args)
        ref = record["evidence_ref"]
        evidence[ref] = record
        trace.emit(case_id=case_id, event_type="tool_result_consumed", actor=agent,
                   tool_name=tool, evidence_refs=[ref])
        return record["data"]

    async def read_policy(topic: str) -> dict[str, Any]:
        assign("policy-agent", f"CHECK_{topic.upper()}_POLICY")
        policy = await read("policy-agent", "get_policy", topic=topic)
        handoff("policy-agent", f"{topic.upper()}_POLICY_READ", list(evidence)[-1:])
        return policy

    def unresolved(reason: str) -> dict[str, Any]:
        output = insufficient_evidence_output(case_id, reason=reason, evidence_refs=evidence)
        output["data_conflicts"] = conflicts
        return output

    def resolved(
        issue: str,
        *,
        status: str,
        actions: list[str],
        parties: list[dict[str, str | None]],
        refunds: list[tuple[str, int]],
        rule: str,
    ) -> dict[str, Any]:
        total = sum(amount for _, amount in refunds)
        if len(refunds) > 10:
            refunds = [(entities["order_ids"][0], total)]
        return {
            "schema_version": OUTPUT_SCHEMA_VERSION,
            "case_id": case_id,
            "assessment": {
                "primary_issue": issue, "case_status": status, "confidence": 0.95,
            },
            "affected_entities": entities,
            "root_cause_analysis": {
                "ranked_causes": [{"cause_code": issue.upper(), "rank": 1}],
                "responsible_parties": parties,
            },
            "evidence_refs": list(evidence),
            "data_conflicts": conflicts,
            "financial_resolution": {
                "currency": "BRL",
                "recommended_refund_brl": total / 100,
                "refund_lines": [
                    {"reason_code": rule.upper(), "amount_brl": amount / 100, "entity_id": entity}
                    for entity, amount in refunds
                ],
            },
            "resolution_actions": actions,
        }

    async def review_shipment(
        order_id: str, order: dict[str, Any], items: list[dict[str, Any]], nonreceipt: bool
    ) -> dict[str, Any]:
        assign("shipment-agent", "CHECK_DELIVERY")
        shipment = await read("shipment-agent", "get_shipment", order_id=order_id)
        delivered = _timestamp(shipment.get("delivered_at"))
        estimate = _timestamp(order.get("order_estimated_delivery_date"))
        handoff("shipment-agent", "DELIVERY_CHECKED", list(evidence)[-1:])
        if delivered is None or estimate is None:
            return unresolved("DELIVERY_DATES_MISSING")
        entities["shipment_ids"] = [shipment["shipment_id"]]

        order_delivery = _timestamp(order.get("order_delivered_customer_date"))
        if order_delivery is not None and order_delivery != delivered:
            sources = await read_policy("data_sources")
            prefer_shipment = sources.get("delivery_date") == (
                "Carrier tracking (shipment) is authoritative over the order record."
            )
            conflicts.append({
                "field": "delivered_at",
                "sources": ["order", "shipment"],
                "selected_source": "shipment" if prefer_shipment else None,
                "resolution_code": "PREFER_CARRIER_TRACKING" if prefer_shipment else "UNRESOLVED",
            })
            if not prefer_shipment:
                return unresolved("DELIVERY_SOURCE_CONFLICT")

        policy = await read_policy("late_delivery")
        if not policy.get("definition"):
            return unresolved("DELIVERY_POLICY_MISSING")
        if nonreceipt or delivered.date() <= estimate.date():
            return resolved("unsupported_claim", status="no_action", actions=[], parties=[],
                            refunds=[], rule="DELIVERY_CONFIRMED")

        handed = _timestamp(shipment.get("handed_to_carrier_at"))
        deadlines = [_timestamp(item.get("shipping_limit_date")) for item in items]
        if handed is None or not deadlines or any(deadline is None for deadline in deadlines):
            return unresolved("HANDOFF_DATES_MISSING")
        if not policy.get("responsibility") or not policy.get("compensation"):
            return unresolved("DELIVERY_POLICY_MISSING")

        latest = max(deadline for deadline in deadlines if deadline is not None)
        if handed > latest:
            issue = "late_delivery_seller"
            sellers = dict.fromkeys(
                item["seller_id"] for item, deadline in zip(items, deadlines, strict=True)
                if deadline == latest
            )
            parties = [{"party_type": "seller", "party_id": seller} for seller in list(sellers)[:5]]
        else:
            issue = "late_delivery_logistics"
            parties = [{"party_type": "logistics_provider", "party_id": shipment.get("carrier_id")}]
        freight = sum(_cents(item["freight_value"]) for item in items)
        return resolved(
            issue, status="action_required",
            actions=["REFUND_SHIPPING_FEE"] if freight else ["REVIEW_DELIVERY_DELAY"],
            parties=parties, refunds=[(order_id, freight)] if freight else [],
            rule="LATE_DELIVERY_FREIGHT",
        )

    async def review_refund(order_id: str) -> dict[str, Any]:
        assign("refund-agent", "CHECK_REFUND_STATUS")
        data = await read("refund-agent", "get_refunds", order_id=order_id)
        rows = data["refunds"]
        handoff("refund-agent", "REFUND_STATUS_READ" if rows else "REFUND_NOT_FOUND",
                list(evidence)[-1:])
        if not rows:
            return unresolved("REFUND_RECORD_MISSING")

        # Use the latest attempt so an earlier failed attempt does not trigger a second refund.
        oldest = datetime.min.replace(tzinfo=UTC)
        refund = max(rows, key=lambda row: _timestamp(row.get("requested_at")) or oldest)
        policy = await read_policy("refund_sla")
        if refund["status"] == "failed" and policy.get("failed_refund"):
            amount = _cents(refund["amount"])
            if amount <= 0:
                return unresolved("FAILED_REFUND_AMOUNT_MISSING")
            return resolved(
                "refund_failed", status="action_required", actions=["REISSUE_REFUND"],
                parties=[{"party_type": "payment_provider", "party_id": refund.get("provider_id")}],
                refunds=[(refund["refund_id"], amount)], rule="FAILED_REFUND",
            )

        requested = _timestamp(refund.get("requested_at"))
        received = _timestamp(case.get("received_at"))
        expected_by = _timestamp(refund.get("expected_by"))
        days = policy.get("processing_days")
        if (
            refund["status"] == "pending" and policy.get("pending_within_sla")
            and requested is not None and received is not None
            and isinstance(days, int) and days >= 0
            and requested <= received <= requested + timedelta(days=days)
            and (expected_by is None or received <= expected_by)
        ):
            return resolved(
                "refund_pending", status="no_action", actions=["INFORM_REFUND_ETA"],
                parties=[], refunds=[], rule="PENDING_WITHIN_SLA",
            )
        return unresolved("REFUND_STATUS_OR_SLA_UNRESOLVED")

    async def investigate() -> dict[str, Any]:
        order_ids = case["referenced_order_ids"]
        if not order_ids:
            return unresolved("ORDER_REFERENCE_MISSING")
        order_id = order_ids[0]
        assign("order-agent", "LOOKUP_ORDER")
        order = await read("order-agent", "get_order", order_id=order_id)
        if order.get("found") is False:
            handoff("order-agent", "ORDER_NOT_FOUND", list(evidence))
            return unresolved("ORDER_NOT_FOUND")
        entities["order_ids"] = [order["order_id"]]

        # Complaint text chooses the specialist. Findings use tool results.
        message = case["customer_message"].casefold()
        if any(phrase in message for phrase in (
            "where is the refund", "haven't received my refund",
        )):
            handoff("order-agent", "ORDER_CHECKED", list(evidence))
            return await review_refund(order_id)

        items = (await read("order-agent", "get_order_items", order_id=order_id))["items"]
        entities["item_ids"] = list(dict.fromkeys(item["item_id"] for item in items))[:20]
        entities["seller_ids"] = list(dict.fromkeys(item["seller_id"] for item in items))[:20]
        handoff("order-agent", "ORDER_CHECKED", list(evidence))
        nonreceipt = "never received order" in message
        if nonreceipt or any(phrase in message for phrase in (
            "promised date", "days late", "week late",
        )):
            return await review_shipment(order_id, order, items, nonreceipt)

        assign("payment-agent", "CHECK_CAPTURES")
        payments = await read("payment-agent", "get_payments", order_id=order_id)
        captures = {
            payment["payment_reference"]: payment
            for payment in payments["payments"]
            if payment["status"] == "captured" and _cents(payment["payment_value"]) > 0
        }
        finding = _review_payments(order_id, order["order_status"], items, captures)
        handoff("payment-agent", finding.issue.upper() if finding else "PAYMENT_UNRESOLVED",
                list(evidence)[-1:])
        if finding is None:
            return unresolved("PAYMENT_UNRESOLVED")

        topic, rule = PAYMENT_RULES[finding.issue]
        policy = await read_policy(topic)
        entity_supported = topic != "refund" or policy.get("refund_line_entity") == "order_id"
        if not policy.get(rule) or not entity_supported:
            return unresolved("PAYMENT_POLICY_UNRESOLVED")
        entities["payment_references"] = list(captures)[:20]
        needs_refund = bool(finding.refunds)
        parties = []
        if needs_refund:
            parties = [{"party_type": PAYMENT_PARTIES[finding.issue], "party_id": None}]
        return resolved(
            finding.issue, status="action_required" if needs_refund else "no_action",
            actions=["ISSUE_REFUND"] if needs_refund else [], parties=parties,
            refunds=finding.refunds, rule=rule,
        )

    output = await investigate()
    failure = _verification_failure(output, evidence)
    if failure:
        output = unresolved(failure)
    trace.emit(
        case_id=case_id, event_type="verification_completed", actor="verifier",
        decision_code=failure or "PASS", evidence_refs=output["evidence_refs"],
    )
    return output
