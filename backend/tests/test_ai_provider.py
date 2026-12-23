"""AIProvider 抽象与 AIAnalyzer 解耦测试。"""

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from app.services.ai.provider import (
    AIProvider,
    ChatResult,
    OpenAICompatibleProvider,
    chat_completion_with_meta,
    message_has_output,
)
from app.services.ai_analyzer import AIAnalyzer


class MockProvider(AIProvider):
    """可注入的 Mock Provider，证明分析逻辑不依赖具体供应商实现。"""

    async def chat_completion(self, messages, **opts):
        return "mock reply"


def test_ai_provider_is_abstract():
    import pytest
    with pytest.raises(TypeError):
        AIProvider()


def test_openai_provider_builds_url():
    p = OpenAICompatibleProvider("https://example.com/api/", "k", "m", timeout=10)
    assert p.api_url == "https://example.com/api/chat/completions"
    assert p.model == "m"
    assert p.timeout == 10


def test_analyzer_runs_with_injected_provider():
    a = AIAnalyzer("https://example.com/api/", "k", "m")
    a._provider = MockProvider()  # 注入 Mock，验证分析链路与具体 provider 解耦

    async def run():
        # analyze -> str
        text = await a.analyze({}, [], [])
        assert isinstance(text, str)
        assert text  # 降级/正常均应返回非空 HTML 字符串

        # last_status -> dict 含 "ok"
        status = a.last_status()
        assert isinstance(status, dict) and "ok" in status

    asyncio.run(run())


# ─── HTTP 层：线程内桩服务器（真实 socket，无外部依赖）──


def _stub_server(response: dict, status: int = 200, captured: list | None = None):
    """启动一次性 OpenAI 兼容桩服务器，返回 (base_url, 清理函数)。"""

    class _Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            if captured is not None:
                captured.append(json.loads(raw.decode("utf-8")))
            body = json.dumps(response).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def cleanup():
        server.shutdown()
        server.server_close()

    return f"http://127.0.0.1:{server.server_address[1]}/v1", cleanup


def test_thinking_model_empty_content_still_alive():
    """混合思考模型回归：预算被推理链耗尽时 content 为空、reasoning_content 非空。

    旧探针只看 content → 误判「模型未返回有效内容（连通性校验失败）」；
    新探针经 message_has_output 判活，应通过。
    """
    url, cleanup = _stub_server({
        "choices": [{
            "message": {"role": "assistant", "content": "",
                        "reasoning_content": "The user just said \""},
            "finish_reason": "length",
        }]
    })
    try:
        p = OpenAICompatibleProvider(url, "k", "m", timeout=5)
        msg = asyncio.run(
            p.chat_completion_message([{"role": "user", "content": "回复 OK"}], max_tokens=5)
        )
        assert msg["content"] == ""
        assert msg["reasoning_content"]
        assert message_has_output(msg)  # 判活通过
        # chat_completion 契约不变：仍返回 str（本例空串）
        assert asyncio.run(p.chat_completion([{"role": "user", "content": "回复 OK"}])) == ""
    finally:
        cleanup()


def test_chat_completion_result_exposes_finish_reason():
    """截断判断依赖 finish_reason：结果对象与兼容辅助都必须透出。"""
    url, cleanup = _stub_server({
        "choices": [{
            "message": {"role": "assistant", "content": "半截回答"},
            "finish_reason": "length",
        }],
        "usage": {"total_tokens": 42},
    })
    try:
        p = OpenAICompatibleProvider(url, "k", "m", timeout=5)
        result = asyncio.run(p.chat_completion_result([{"role": "user", "content": "hi"}]))
        assert isinstance(result, ChatResult)
        assert result.content == "半截回答"
        assert result.finish_reason == "length"
        assert result.usage["total_tokens"] == 42
        assert p.last_finish_reason == "length"
        text, finish = asyncio.run(
            chat_completion_with_meta(p, [{"role": "user", "content": "hi"}])
        )
        assert text == "半截回答"
        assert finish == "length"
    finally:
        cleanup()


def test_chat_completion_with_meta_supports_legacy_provider():
    class LegacyProvider:
        last_finish_reason = "length"

        async def chat_completion(self, messages, **opts):
            return "旧实现"

    text, finish = asyncio.run(
        chat_completion_with_meta(LegacyProvider(), [{"role": "user", "content": "hi"}])
    )
    assert text == "旧实现"
    assert finish == "length"


def test_chat_completion_forwards_tools_and_tool_choice():
    captured: list = []
    url, cleanup = _stub_server(
        {"choices": [{"message": {"role": "assistant", "content": "OK"}}]},
        captured=captured,
    )
    tools = [{
        "type": "function",
        "function": {
            "name": "mcp__zabbix__get_host_cpu",
            "description": "查询 CPU",
            "parameters": {"type": "object", "properties": {}},
        },
    }]
    try:
        p = OpenAICompatibleProvider(url, "k", "m", timeout=5)
        msg = asyncio.run(p.chat_completion_message(
            [{"role": "user", "content": "hi"}],
            tools=tools,
            tool_choice="auto",
        ))
        assert msg["content"] == "OK"
        assert captured[0]["tools"] == tools
        assert captured[0]["tool_choice"] == "auto"
    finally:
        cleanup()


def test_chat_completion_null_content_returns_empty_string():
    """部分服务端返回 content=null：chat_completion 须给空串而非 None（-> str 契约）。"""
    url, cleanup = _stub_server(
        {"choices": [{"message": {"role": "assistant", "content": None}}]}
    )
    try:
        p = OpenAICompatibleProvider(url, "k", "m", timeout=5)
        assert asyncio.run(p.chat_completion([{"role": "user", "content": "hi"}])) == ""
    finally:
        cleanup()


def test_http_error_carries_server_message():
    """4xx/5xx 异常须携带服务端 error 体（如 model_not_found 的「模型未加载」提示）。"""
    url, cleanup = _stub_server(
        {"error": {"message": 'The model "X" is not loaded; currently serving "y".',
                   "code": "model_not_found"}},
        status=404,
    )
    try:
        p = OpenAICompatibleProvider(url, "k", "X", timeout=5)
        with pytest.raises(httpx.HTTPStatusError) as ei:
            asyncio.run(p.chat_completion([{"role": "user", "content": "hi"}]))
        assert "not loaded" in str(ei.value)
        assert "404" in str(ei.value)
    finally:
        cleanup()


def _stub_models_server(response: dict, status: int = 200):
    """一次性 GET 桩服务器（模拟 {base}/models 端点或 404），返回 (base_url, 清理函数)。"""

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps(response).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def cleanup():
        server.shutdown()
        server.server_close()

    return f"http://127.0.0.1:{server.server_address[1]}/v1", cleanup


def test_list_models_returns_sorted_unique_ids():
    url, cleanup = _stub_models_server({
        "data": [{"id": "b"}, {"id": "a"}, {"id": "a"}, {"no_id": 1}, "junk"],
    })
    try:
        p = OpenAICompatibleProvider(url, "k", "m", timeout=5)
        assert asyncio.run(p.list_models()) == ["a", "b"]
    finally:
        cleanup()


def test_list_models_strips_chat_completions_suffix():
    """地址已带 /chat/completions 时，models 仍须打到 {base}/models 而非双重后缀。"""
    url, cleanup = _stub_models_server({"data": [{"id": "m1"}]})
    try:
        p = OpenAICompatibleProvider(url + "/chat/completions", "k", "m", timeout=5)
        assert asyncio.run(p.list_models()) == ["m1"]
    finally:
        cleanup()


def test_list_models_http_error_carries_message():
    """网关不支持 /models（404）时异常须携带服务端错误信息，供前端降级提示。"""
    url, cleanup = _stub_models_server({"error": {"message": "unsupported"}}, status=404)
    try:
        p = OpenAICompatibleProvider(url, "k", "m", timeout=5)
        with pytest.raises(httpx.HTTPStatusError) as ei:
            asyncio.run(p.list_models())
        assert "unsupported" in str(ei.value)
    finally:
        cleanup()


@pytest.mark.parametrize("message,expected", [
    ({"content": "OK"}, True),
    ({"content": "", "reasoning_content": "thinking..."}, True),
    ({"content": "   ", "reasoning_content": None}, False),
    ({"content": None, "reasoning_content": None}, False),
    ({}, False),
])
def test_message_has_output(message, expected):
    assert message_has_output(message) is expected
