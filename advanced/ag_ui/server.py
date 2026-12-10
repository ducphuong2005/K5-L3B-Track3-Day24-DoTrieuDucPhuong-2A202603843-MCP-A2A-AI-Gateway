"""Stream a Day 24 investigation through AG-UI without changing the solver."""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from uuid import uuid4

from ag_ui import core
from ag_ui.encoder import EventEncoder
from starlette.applications import Starlette
from starlette.responses import FileResponse, JSONResponse, StreamingResponse
from starlette.routing import Route

from student_agent.cases import load_case_set
from student_agent.config import Settings
from student_agent.contracts import Contracts
from student_agent.mcp_gateway import connect_gateway
from student_agent.resilience import GatewayError, ResilientGateway, ToolOutcome, idempotency_key
from student_agent.trace import TraceWriter
from student_agent.workflow import solve_case

ROOT = Path(__file__).resolve().parents[2]
VISIBLE_TRACE = {
    "occurred_at",
    "event_type",
    "actor",
    "target",
    "decision_code",
    "tool_name",
    "evidence_refs",
}


class ObservingGateway:
    def __init__(self, inner: ResilientGateway, emit):
        self.inner = inner
        self.emit = emit

    async def list_tools(self):
        return await self.inner.list_tools()

    async def call(self, tool_name: str, *, case_id: str, **args):
        call_id = uuid4().hex
        self.emit(core.ToolCallStartEvent(toolCallId=call_id, toolCallName=tool_name))
        self.emit(
            core.ToolCallArgsEvent(
                toolCallId=call_id,
                delta=json.dumps({"case_id": case_id}),
            )
        )
        before = self.inner.stats.retries
        summary = {"status": "error"}
        try:
            evidence = await self.inner.call(tool_name, case_id=case_id, **args)
            summary = {
                "status": "ok",
                "evidence_ref": evidence["evidence_ref"],
                "domain": evidence["domain"],
                "found": evidence["data"].get("found", True),
            }
            return evidence
        except GatewayError as error:
            summary["kind"] = str(error.kind)
            raise
        finally:
            summary["retries"] = self.inner.stats.retries - before
            self.emit(core.ToolCallEndEvent(toolCallId=call_id))
            self.emit(
                core.ToolCallResultEvent(
                    messageId=uuid4().hex,
                    toolCallId=call_id,
                    content=json.dumps(summary),
                    role="tool",
                )
            )

    async def try_call(self, tool_name: str, *, case_id: str, **args):
        key = idempotency_key(case_id, tool_name, args)
        try:
            evidence = await self.call(tool_name, case_id=case_id, **args)
        except GatewayError as error:
            return ToolOutcome(False, None, error.kind, str(error), key)
        return ToolOutcome(True, evidence, None, None, key)


class ObservingTrace:
    def __init__(self, writer: TraceWriter, emit):
        self.writer = writer
        self.push = emit
        self.steps = {}

    def emit(self, **kwargs):
        event = self.writer.emit(**kwargs)
        kind = event["event_type"]
        if kind == "task_assigned":
            target = event["target"]
            name = f"{target}:{event['decision_code']}"
            self.steps.setdefault(target, []).append(name)
            self.push(core.StepStartedEvent(stepName=name))
        elif kind == "handoff" and self.steps.get(event["actor"]):
            self.push(core.StepFinishedEvent(stepName=self.steps[event["actor"]].pop()))

        visible = {key: value for key, value in event.items() if key in VISIBLE_TRACE}
        self.push(
            core.StateDeltaEvent(delta=[{"op": "add", "path": "/timeline/-", "value": visible}])
        )
        return event

    def finish_steps(self):
        for names in self.steps.values():
            while names:
                self.push(core.StepFinishedEvent(stepName=names.pop()))


def public_output(result: dict) -> dict:
    """Keep the decision and references, omitting IDs unrelated to the chat."""
    money = result["financial_resolution"]
    return {
        "case_id": result["case_id"],
        "assessment": result["assessment"],
        "financial_resolution": {
            "currency": money["currency"],
            "recommended_refund_brl": money["recommended_refund_brl"],
            "refund_lines": [
                {key: line[key] for key in ("reason_code", "amount_brl")}
                for line in money["refund_lines"]
            ],
        },
        "responsible_parties": [
            party["party_type"] for party in result["root_cause_analysis"]["responsible_parties"]
        ],
        "data_conflicts": result["data_conflicts"],
        "evidence_refs": result["evidence_refs"],
        "resolution_actions": result["resolution_actions"],
    }


PARTIES = {
    "seller": "người bán",
    "logistics_provider": "hãng vận chuyển",
    "platform": "sàn giao dịch",
    "payment_provider": "cổng thanh toán",
    "customer": "khách hàng",
    "unknown": "chưa xác định",
}


def answer(question: str, output: dict) -> str:
    question = question.casefold()
    amount = output["financial_resolution"]["recommended_refund_brl"]
    parties = ", ".join(PARTIES.get(p, p) for p in output["responsible_parties"])
    if any(term in question for term in ("bằng chứng", "evidence", "nguồn")):
        refs = ", ".join(output["evidence_refs"])
        return f"Bằng chứng đã trích dẫn: {refs}." if refs else "Không có ref trong kết quả này."
    if any(term in question for term in ("chịu trách nhiệm", "responsible", "bên nào")):
        return (
            f"Bên chịu trách nhiệm: {parties}."
            if parties
            else "Chưa chỉ định bên chịu trách nhiệm."
        )
    if any(term in question for term in ("bao nhiêu", "tiền hoàn", "how much", "refund")):
        return f"Số tiền hoàn đề xuất là {amount:.2f} BRL."
    assessment = output["assessment"]
    confidence = f"{assessment['confidence']:.0%}"
    return (
        f"{output['case_id']}: {assessment['primary_issue']}, độ tin cậy {confidence}. "
        f"Số tiền hoàn đề xuất là {amount:.2f} BRL."
    )


def text_message(emit, text: str) -> None:
    message_id = uuid4().hex
    emit(core.TextMessageStartEvent(messageId=message_id, role="assistant"))
    emit(core.TextMessageContentEvent(messageId=message_id, delta=text))
    emit(core.TextMessageEndEvent(messageId=message_id))


@asynccontextmanager
async def live_gateway(root: Path, contracts: Contracts):
    settings = Settings.load(root)
    async with connect_gateway(settings.mcp_endpoint, settings.team_api_key, contracts) as raw:
        yield ResilientGateway(raw)


def create_app(root: Path = ROOT, solver=solve_case, gateway_factory=None) -> Starlette:
    case_set = load_case_set(root)
    contracts = Contracts(root / "contracts" / "schemas")
    writer = TraceWriter(root / "traces" / "agui-trace.jsonl", contracts)
    threads = {}
    active = set()

    async def home(request):
        return FileResponse(Path(__file__).with_name("index.html"))

    async def cases(request):
        return JSONResponse({"case_ids": case_set.case_ids})

    async def run(request):
        try:
            payload = core.RunAgentInput.model_validate(await request.json())
        except ValueError:
            return JSONResponse({"error": "RunAgentInput không hợp lệ."}, status_code=400)

        queue = asyncio.Queue()
        emit = queue.put_nowait
        ids = {"threadId": payload.thread_id, "runId": payload.run_id}

        async def produce():
            emit(core.RunStartedEvent(**ids))
            trace = None
            locked = False
            try:
                props = payload.forwarded_props
                mode = (
                    props.get("mode", "investigate") if isinstance(props, dict) else "investigate"
                )
                if mode == "chat":
                    output = threads.get(payload.thread_id)
                    questions = [m.content for m in payload.messages if m.role == "user"]
                    if payload.thread_id in active or not output or not questions:
                        emit(
                            core.RunErrorEvent(message="Hãy hoàn tất điều tra trước khi hỏi tiếp.")
                        )
                        return
                    question = questions[-1]
                    if not isinstance(question, str) or not question.strip():
                        emit(core.RunErrorEvent(message="Cần nhập câu hỏi dạng văn bản."))
                        return
                    text_message(emit, answer(question, output))
                elif mode == "investigate":
                    state = payload.state
                    case_id = state.get("case_id") if isinstance(state, dict) else None
                    if not isinstance(case_id, str) or case_id not in case_set.cases:
                        emit(core.RunErrorEvent(message="Không tìm thấy case cần điều tra."))
                        return
                    if payload.thread_id in active:
                        emit(core.RunErrorEvent(message="Thread này đang có một lượt điều tra."))
                        return
                    active.add(payload.thread_id)
                    locked = True
                    threads.pop(payload.thread_id, None)
                    emit(
                        core.StateSnapshotEvent(
                            snapshot={
                                "case_id": case_id,
                                "status": "running",
                                "output": None,
                                "timeline": [],
                            }
                        )
                    )
                    trace = ObservingTrace(writer, emit)
                    trace.emit(case_id=case_id, event_type="case_received", actor="coordinator")
                    gateway = (gateway_factory or live_gateway)(root, contracts)
                    async with gateway as source:
                        result = await solver(
                            case_set.cases[case_id], ObservingGateway(source, emit), trace
                        )
                    contracts.validate_output(result, "AG-UI solver output")
                    if result["case_id"] != case_id:
                        raise ValueError("wrong output case id")
                    trace.finish_steps()
                    trace.emit(case_id=case_id, event_type="case_finalized", actor="coordinator")
                    output = public_output(result)
                    threads[payload.thread_id] = output
                    emit(
                        core.StateDeltaEvent(
                            delta=[
                                {"op": "replace", "path": "/output", "value": output},
                                {"op": "replace", "path": "/status", "value": "done"},
                            ]
                        )
                    )
                    text_message(emit, answer("", output))
                else:
                    emit(core.RunErrorEvent(message="Chế độ chạy không hợp lệ."))
                    return
                emit(core.RunFinishedEvent(**ids))
            except Exception as error:
                if trace:
                    trace.finish_steps()
                emit(
                    core.RunErrorEvent(
                        message=f"Điều tra dừng vì lỗi {type(error).__name__}.",
                        code="INVESTIGATION_FAILED",
                    )
                )
            finally:
                if locked:
                    active.discard(payload.thread_id)

        async def stream():
            encoder = EventEncoder()
            task = asyncio.create_task(produce())
            try:
                while True:
                    event = await queue.get()
                    yield encoder.encode(event)
                    if isinstance(event, (core.RunFinishedEvent, core.RunErrorEvent)):
                        break
            finally:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    return Starlette(
        routes=[Route("/", home), Route("/cases", cases), Route("/ag-ui", run, methods=["POST"])]
    )


app = create_app()
