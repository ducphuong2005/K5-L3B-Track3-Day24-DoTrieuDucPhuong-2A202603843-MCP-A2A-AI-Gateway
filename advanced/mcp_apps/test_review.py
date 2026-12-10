import asyncio
import json

from mcp import Client

from .server import UI_URI, create_server


def test_mcp_review_in_process(tmp_path):
    case_id = "L3A_TEST_001"
    output = {
        "assessment": {"primary_issue": "insufficient_evidence", "confidence": 0.2},
        "financial_resolution": {"recommended_refund_brl": 0, "refund_lines": []},
        "root_cause_analysis": {"responsible_parties": []},
        "data_conflicts": [],
        "evidence_refs": ["ev_linked", "ev_unlinked"],
    }
    (tmp_path / "outputs").mkdir()
    path = tmp_path / "outputs" / f"{case_id}.json"
    original = json.dumps(output)
    path.write_text(original)
    (tmp_path / "traces").mkdir()
    (tmp_path / "traces" / "trace.jsonl").write_text(
        json.dumps(
            {
                "case_id": case_id,
                "actor": "order-agent",
                "event_type": "tool_result_consumed",
                "evidence_refs": ["ev_linked"],
            }
        )
        + "\n"
        + json.dumps(
            {
                "case_id": "OTHER_CASE",
                "actor": "other-agent",
                "event_type": "tool_result_consumed",
                "evidence_refs": ["ev_unlinked"],
            }
        )
        + "\n"
    )

    async def check():
        async with Client(create_server(tmp_path)) as c:
            tools = {tool.name: tool for tool in (await c.list_tools()).tools}
            assert tools["review_case"].meta["ui"]["resourceUri"] == UI_URI
            assert tools["flag_case"].meta["ui"]["visibility"] == ["app"]
            resource = (await c.read_resource(UI_URI)).contents[0]
            assert resource.mime_type == "text/html;profile=mcp-app"
            assert "ui/initialize" in resource.text

            review = await c.call_tool("review_case", {"case_id": case_id})
            assert not review.is_error and review.content[0].text
            assert review.structured_content["evidence_refs"] == [
                {"evidence_ref": "ev_linked", "agents": ["order-agent"], "linked": True},
                {"evidence_ref": "ev_unlinked", "agents": [], "linked": False},
            ]
            rejected = await c.call_tool("review_case", {"case_id": "../secrets"})
            assert rejected.is_error
            invalid = await c.call_tool("flag_case", {"case_id": case_id, "reason_code": "bad"})
            assert invalid.is_error

            args = {"case_id": case_id, "reason_code": "VERIFY_EVIDENCE"}
            assert (await c.call_tool("flag_case", args)).structured_content["created"]
            assert not (await c.call_tool("flag_case", args)).structured_content["created"]
            assert (await c.call_tool("list_flagged")).structured_content == {"flags": [args]}
            assert (await c.call_tool("list_cases")).structured_content == {"case_ids": [case_id]}

    asyncio.run(check())
    assert path.read_text() == original
    assert len((tmp_path / "review" / "flags.jsonl").read_text().splitlines()) == 1
