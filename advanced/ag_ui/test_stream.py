import asyncio
import json
import shutil
from collections import Counter, defaultdict
from contextlib import asynccontextmanager

import httpx2

from student_agent.resilience import ResilientGateway, RetryPolicy

from .server import ROOT, create_app

CASE = "L3A_TEST_001"


class MockEvidence:
    """Four MCP responses with one transient 503 on the first payment attempt."""

    def __init__(self):
        self.calls = Counter()

    async def call(self, tool_name, *, case_id, **args):
        assert case_id == CASE
        self.calls[tool_name] += 1
        if tool_name == "get_payments" and self.calls[tool_name] == 1:
            raise RuntimeError("503 service unavailable")
        domain, data = {
            "get_order": ("order", {"order_id": "private-order-id", "order_status": "canceled"}),
            "get_order_items": ("item", {"items": []}),
            "get_payments": (
                "payment",
                {
                    "payments": [
                        {
                            "payment_reference": "private-payment-id",
                            "status": "captured",
                            "payment_value": 10,
                        }
                    ]
                },
            ),
            "get_policy": (
                "policy",
                {
                    "canceled_or_unavailable_after_payment": "Refund the full capture.",
                    "refund_line_entity": "order_id",
                },
            ),
        }[tool_name]
        return {"domain": domain, "data": data, "evidence_ref": f"ev_SIM_{tool_name:0<28}"}


def fixture_root(tmp_path):
    shutil.copytree(ROOT / "contracts", tmp_path / "contracts")
    (tmp_path / "inputs").mkdir()
    cases = [f"L3A_TEST_{i:03}" for i in range(1, 101)]
    manifest = {"variant_id": "l3a", "case_set_version": "test-v1", "case_ids": cases}
    (tmp_path / "case-set.json").write_text(json.dumps(manifest))
    for cid in cases:
        fixture = {
            "case_id": cid,
            "customer_message": "Canceled and charged. Private complaint.",
            "referenced_order_ids": ["private-order-id"],
        }
        (tmp_path / "inputs" / f"{cid}.json").write_text(json.dumps(fixture))
    return tmp_path


async def ask(client, mode="investigate", thread="thread", question=""):
    response = await client.post(
        "/ag-ui",
        json={
            "threadId": thread,
            "runId": mode,
            "state": {"case_id": CASE},
            "messages": [{"id": "q", "role": "user", "content": question}] if question else [],
            "tools": [],
            "context": [],
            "forwardedProps": {"mode": mode},
        },
    )
    assert response.status_code == 200 and response.headers["content-type"].startswith(
        "text/event-stream"
    )
    return [
        json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")
    ]


def test_investigate_and_follow_up(tmp_path):
    root = fixture_root(tmp_path)
    mock = MockEvidence()

    @asynccontextmanager
    async def factory(_root, _contracts):
        yield ResilientGateway(mock, policy=RetryPolicy(base_delay=0, jitter=0))

    async def check():
        app = create_app(root, gateway_factory=factory)
        async with httpx2.AsyncClient(
            base_url="http://local", transport=httpx2.ASGITransport(app=app)
        ) as client:
            events = await ask(client)
            types = [event["type"] for event in events]
            assert types[0] == "RUN_STARTED" and types[-1] == "RUN_FINISHED"
            assert types.count("RUN_STARTED") == 1 and types.count("RUN_FINISHED") == 1
            assert "RUN_ERROR" not in types
            calls, messages, steps = defaultdict(list), defaultdict(list), defaultdict(list)
            state = None
            for event in events:
                kind = event["type"]
                if kind.startswith("TOOL_CALL_"):
                    calls[event["toolCallId"]].append(kind)
                    if kind == "TOOL_CALL_RESULT":
                        assert "data" not in json.loads(event["content"])
                if kind.startswith("TEXT_MESSAGE_"):
                    messages[event["messageId"]].append(kind)
                if kind.startswith("STEP_"):
                    steps[event["stepName"]].append(kind)
                if kind == "STATE_SNAPSHOT":
                    state = event["snapshot"]
                if kind == "STATE_DELTA":
                    for patch in event["delta"]:
                        if patch["op"] == "add":
                            assert patch["path"] == "/timeline/-"
                            state["timeline"].append(patch["value"])
                        else:
                            assert patch["op"] == "replace"
                            state[patch["path"][1:]] = patch["value"]
            assert len(calls) == 4
            assert all(
                seq == ["TOOL_CALL_START", "TOOL_CALL_ARGS", "TOOL_CALL_END", "TOOL_CALL_RESULT"]
                for seq in calls.values()
            )
            assert messages and all(
                seq == ["TEXT_MESSAGE_START", "TEXT_MESSAGE_CONTENT", "TEXT_MESSAGE_END"]
                for seq in messages.values()
            )
            assert steps and all(seq == ["STEP_STARTED", "STEP_FINISHED"] for seq in steps.values())
            assert state["status"] == "done" and state["output"]["case_id"] == CASE
            assert {
                "case_received",
                "task_assigned",
                "handoff",
                "verification_completed",
                "case_finalized",
            } <= {e["event_type"] for e in state["timeline"]}
            assert "private-" not in json.dumps(events) and "Private complaint" not in json.dumps(
                events
            )
            retries = [
                json.loads(e["content"])["retries"]
                for e in events
                if e["type"] == "TOOL_CALL_RESULT"
            ]
            assert retries == [0, 0, 1, 0]
            before = mock.calls.copy()

            followup = await ask(client, "chat", question="hoàn bao nhiêu?")
            assert [event["type"] for event in followup] == [
                "RUN_STARTED",
                "TEXT_MESSAGE_START",
                "TEXT_MESSAGE_CONTENT",
                "TEXT_MESSAGE_END",
                "RUN_FINISHED",
            ]
            assert len({e["messageId"] for e in followup[1:4]}) == 1
            assert "10.00 BRL" in followup[2]["delta"]
            assert mock.calls == before
            missing = await ask(client, "chat", thread="other-thread", question="hoàn bao nhiêu?")
            assert [e["type"] for e in missing] == ["RUN_STARTED", "RUN_ERROR"]

    asyncio.run(check())
    assert (root / "traces" / "agui-trace.jsonl").is_file()
    assert not (root / "traces" / "trace.jsonl").exists()


def test_solver_error_is_terminal(tmp_path):
    @asynccontextmanager
    async def factory(_root, _contracts):
        yield None

    async def broken(_case, _gateway, _trace):
        raise NotImplementedError("private error details")

    async def check():
        app = create_app(fixture_root(tmp_path), solver=broken, gateway_factory=factory)
        async with httpx2.AsyncClient(
            base_url="http://local", transport=httpx2.ASGITransport(app=app)
        ) as client:
            events = await ask(client)
        assert events[0]["type"] == "RUN_STARTED"
        assert events[-1]["type"] == "RUN_ERROR"
        assert "NotImplementedError" in events[-1]["message"]
        assert "private error details" not in events[-1]["message"]
        assert not any(e["type"] == "RUN_FINISHED" for e in events)

    asyncio.run(check())
