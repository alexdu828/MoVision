"""MCP 工具扩展层与追问 Function Calling 循环测试。"""

import asyncio
import json

from app.services.ai.followup import FollowUpGenerator
from app.services.ai.mcp import (
    MCP_MAX_RESULT_CHARS,
    MCP_MAX_ROUNDS,
    MCPToolSpec,
    clear_mcp_clients,
    discover_mcp_tools,
    get_mcp_clients,
    register_mcp_client,
    stringify_mcp_result,
    unregister_mcp_client,
)


CPU_SPEC = MCPToolSpec(
    server="zabbix",
    name="get_host_cpu",
    description="查询主机 CPU 使用率",
    input_schema={
        "type": "object",
        "properties": {"host": {"type": "string"}},
        "required": ["host"],
    },
)


class FakeMCP:
    server_name = "zabbix"

    def __init__(self, result=None, fail=False):
        self.result = result if result is not None else {"host": "db-master", "cpu": 91.2}
        self.fail = fail
        self.calls = []

    async def list_tools(self):
        return [CPU_SPEC]

    async def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        if self.fail:
            raise RuntimeError("MCP timeout")
        return self.result


class FakeProvider:
    def __init__(self, responses):
        self.responses = list(responses)
        self.message_calls = []
        self.completion_calls = []
        self.last_finish_reason = ""

    async def chat_completion_message(self, messages, **opts):
        self.message_calls.append({
            "messages": [dict(m) for m in messages],
            "opts": dict(opts),
        })
        response = self.responses.pop(0)
        self.last_finish_reason = str(response.get("finish_reason") or "")
        return response

    async def chat_completion(self, messages, **opts):
        self.completion_calls.append((messages, opts))
        return "纯文本回答"


def _tool_call(call_id, name, arguments):
    return {
        "id": call_id,
        "type": "function",
        "function": {
            "name": name,
            "arguments": arguments if isinstance(arguments, str) else json.dumps(arguments),
        },
    }


def test_registry_register_dedupe_and_unregister():
    clear_mcp_clients()
    first = FakeMCP()
    second = FakeMCP()
    try:
        register_mcp_client(first)
        register_mcp_client(first)
        register_mcp_client(second)
        assert get_mcp_clients() == [first, second]
        unregister_mcp_client(first)
        assert get_mcp_clients() == [second]
    finally:
        clear_mcp_clients()


def test_tool_spec_openai_name_sanitizes_and_avoids_long_collisions():
    a = MCPToolSpec(server="zabbix prod", name="host.get/cpu", description="d")
    b = MCPToolSpec(server="zabbix prod", name="host_get_cpu", description="d")
    assert a.openai_name == "mcp__zabbix_prod__host_get_cpu"
    assert a.openai_name == b.openai_name
    long_a = MCPToolSpec(server="s" * 40, name="n" * 40)
    long_b = MCPToolSpec(server="s" * 40, name="n" * 41)
    assert len(long_a.openai_name) <= 64
    assert long_a.openai_name != long_b.openai_name
    tool = a.to_openai_tool()
    assert tool["type"] == "function"
    assert tool["function"]["name"] == a.openai_name
    assert tool["function"]["parameters"]["type"] == "object"


def test_discover_tools_tolerates_failing_client_and_duplicates():
    class BrokenMCP:
        server_name = "broken"

        async def list_tools(self):
            raise RuntimeError("list failed")

        async def call_tool(self, name, arguments):
            return None

    good = FakeMCP()
    duplicate = FakeMCP()
    index = asyncio.run(discover_mcp_tools([BrokenMCP(), good, duplicate]))
    assert list(index) == ["mcp__zabbix__get_host_cpu"]
    assert index["mcp__zabbix__get_host_cpu"] == (good, CPU_SPEC)


def test_stringify_mcp_result_truncates():
    assert stringify_mcp_result({"ok": True}) == '{"ok": true}'
    assert len(stringify_mcp_result("x" * (MCP_MAX_RESULT_CHARS + 100))) == MCP_MAX_RESULT_CHARS


def test_generator_runs_tool_call_round_then_final_answer():
    mcp = FakeMCP()
    provider = FakeProvider([
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                _tool_call("call_1", "mcp__zabbix__get_host_cpu", {"host": "db-master"}),
            ],
        },
        {"role": "assistant", "content": "CPU 使用率 91.2%，属于异常。"},
    ])
    generator = FollowUpGenerator("http://ai.test/v1", "k", "m", mcp_clients=[mcp])
    generator._provider = provider

    text, records = asyncio.run(
        generator.answer_with_tools([{"role": "user", "content": "查 db-master CPU"}])
    )

    assert text == "CPU 使用率 91.2%，属于异常。"
    assert mcp.calls == [("get_host_cpu", {"host": "db-master"})]
    assert len(records) == 1
    record = records[0]
    assert record["id"] == "call_1"
    assert record["server"] == "zabbix"
    assert record["tool"] == "get_host_cpu"
    assert record["arguments"] == {"host": "db-master"}
    assert "91.2" in record["result"]
    assert record["error"] == ""

    first = provider.message_calls[0]
    assert first["opts"]["tools"][0]["function"]["name"] == "mcp__zabbix__get_host_cpu"
    assert first["opts"]["tool_choice"] == "auto"
    second = provider.message_calls[1]
    assert second["messages"][-2]["tool_calls"][0]["id"] == "call_1"
    tool_msg = second["messages"][-1]
    assert tool_msg["role"] == "tool"
    assert tool_msg["tool_call_id"] == "call_1"
    payload = json.loads(tool_msg["content"])
    assert payload["ok"] is True
    assert "91.2" in payload["result"]


def test_generator_converts_bad_args_unknown_tool_and_mcp_error_to_tool_messages():
    mcp = FakeMCP(fail=True)
    provider = FakeProvider([
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                _tool_call("call_unknown", "mcp__zabbix__nope", {"host": "a"}),
                _tool_call("call_bad_json", "mcp__zabbix__get_host_cpu", "{bad json"),
                _tool_call("call_error", "mcp__zabbix__get_host_cpu", {"host": "b"}),
            ],
        },
        {"role": "assistant", "content": "工具不可用，按已有报告回答。"},
    ])
    generator = FollowUpGenerator("http://ai.test/v1", "k", "m", mcp_clients=[mcp])
    generator._provider = provider

    text, records = asyncio.run(
        generator.answer_with_tools([{"role": "user", "content": "查 CPU"}])
    )

    assert text == "工具不可用，按已有报告回答。"
    assert mcp.calls == [("get_host_cpu", {"host": "b"})]
    assert [r["id"] for r in records] == ["call_unknown", "call_bad_json", "call_error"]
    assert "未知工具" in records[0]["error"]
    assert "合法 JSON" in records[1]["error"]
    assert "MCP timeout" in records[2]["error"]
    assert records[2]["result"] == ""
    tool_msgs = [m for m in provider.message_calls[1]["messages"] if m["role"] == "tool"]
    assert len(tool_msgs) == 3
    assert all(json.loads(m["content"])["ok"] is False for m in tool_msgs)


def test_generator_truncates_tool_result_and_stops_at_max_rounds():
    mcp = FakeMCP(result="y" * (MCP_MAX_RESULT_CHARS + 50))
    responses = []
    for idx in range(MCP_MAX_ROUNDS):
        responses.append({
            "role": "assistant",
            "content": "",
            "tool_calls": [
                _tool_call(f"call_{idx}", "mcp__zabbix__get_host_cpu", {"host": "db-master"}),
            ],
        })
    responses.append({"role": "assistant", "content": "达到轮次上限后的最终回答"})
    provider = FakeProvider(responses)
    generator = FollowUpGenerator("http://ai.test/v1", "k", "m", mcp_clients=[mcp])
    generator._provider = provider

    text, records = asyncio.run(
        generator.answer_with_tools([{"role": "user", "content": "查 CPU"}])
    )

    assert text == "达到轮次上限后的最终回答"
    assert len(records) == MCP_MAX_ROUNDS
    assert all(len(r["result"]) == MCP_MAX_RESULT_CHARS for r in records)
    assert len(provider.message_calls) == MCP_MAX_ROUNDS + 1
    assert provider.message_calls[-1]["opts"]["tool_choice"] == "none"


def test_generator_without_mcp_keeps_single_text_completion():
    provider = FakeProvider([])
    generator = FollowUpGenerator("http://ai.test/v1", "k", "m")
    generator._provider = provider

    text, records = asyncio.run(
        generator.answer_with_tools([{"role": "user", "content": "hi"}])
    )

    assert text == "纯文本回答"
    assert records == []
    assert provider.message_calls == []
    assert len(provider.completion_calls) == 1
    assert provider.completion_calls[0][1]["max_tokens"] >= 4000


def test_generator_exposes_mcp_final_finish_reason():
    mcp = FakeMCP()
    provider = FakeProvider([
        {
            "role": "assistant",
            "content": "半截回答",
            "finish_reason": "length",
        },
    ])
    generator = FollowUpGenerator("http://ai.test/v1", "k", "m", mcp_clients=[mcp])
    generator._provider = provider

    text, records = asyncio.run(
        generator.answer_with_tools([{"role": "user", "content": "hi"}])
    )

    assert text == "半截回答"
    assert records == []
    assert generator.last_finish_reason == "length"
    assert generator.last_truncated is True


def test_generator_list_tools_failure_falls_back_to_text_completion():
    class BrokenListMCP:
        server_name = "broken"

        async def list_tools(self):
            raise RuntimeError("down")

        async def call_tool(self, name, arguments):
            return None

    provider = FakeProvider([])
    generator = FollowUpGenerator("http://ai.test/v1", "k", "m", mcp_clients=[BrokenListMCP()])
    generator._provider = provider

    text, records = asyncio.run(
        generator.answer_with_tools([{"role": "user", "content": "hi"}])
    )

    assert text == "纯文本回答"
    assert records == []
    assert provider.message_calls == []
    assert len(provider.completion_calls) == 1
