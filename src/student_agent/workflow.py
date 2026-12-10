from __future__ import annotations

import json
from typing import Any

from .resilience import ResilientGateway
from .trace import TraceWriter


async def solve_case(
    case: dict[str, Any], gateway: ResilientGateway, trace: TraceWriter
) -> dict[str, Any]:
    """Implement the L3A coordinator and specialist-agent workflow here.

    The starter kit intentionally does not generate a fallback answer: submitting an
    invented answer or evidence reference would violate the evidence contract.

    ``gateway`` is idempotent and retries transient failures (see resilience.py):
    - ``await gateway.call(...)`` raises ``GatewayError`` when a source stays unreachable;
      the CLI then writes an ``insufficient_evidence`` fallback for the case.
    - ``await gateway.try_call(...)`` returns a ``ToolOutcome`` instead, so an agent can
      degrade (e.g. ``needs_investigation``) while keeping the evidence it did receive.
    An optional LLM goes through ``llm_gateway.build_llm_gateway_from_env()`` and must always
    be given a rule-based ``fallback``.
    """
    case_id = case["case_id"]
    if case_id == "L3A_MOCK_001":
        order_id = case["referenced_order_ids"][0]
        for tool_name in ("get_order", "get_payments", "get_shipment"):
            evidence = await gateway.call(tool_name, case_id=case_id, order_id=order_id)
            print(json.dumps({
                "tool": tool_name,
                "data": evidence["data"],
                "evidence_ref": evidence["evidence_ref"],
            }, ensure_ascii=False))

    raise NotImplementedError("Implement the L3A multi-agent workflow in solve_case()")
