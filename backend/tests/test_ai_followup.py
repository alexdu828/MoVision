"""深度根因分析追问端点：多轮会话、图片/文本附件与错误处理测试。"""

import asyncio
import io
import json

import pytest
from fastapi import HTTPException, UploadFile
from starlette.datastructures import Headers

from app.routers.reports import ai as reports_router
from app.services.ai import followup
from app.services.ai.mcp import clear_mcp_clients

CFG = {
    "api_url": "http://ai.test/v1",
    "api_key": "test-key",
    "model": "test-model",
    "timeout": 30,
    "max_tokens": 600,
    "temperature": 0.2,
}

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
CONTEXT = {
    "scope": "已选问题 1 条（巡检报告 0 · Zabbix 1）",
    "risk_level": "low",
    "summary": "处理器固件限速降频。",
    "report_markdown": "## 一、故障概览\n\n处理器固件限速降频。\n\n## 二、故障链分析\n\n1. 固件电源策略限制。",
    "stats": {"total": 1},
}


@pytest.fixture(autouse=True)
def _clean_followup_sessions():
    followup.clear_followup_sessions()
    clear_mcp_clients()
    yield
    followup.clear_followup_sessions()
    clear_mcp_clients()


def _upload(name: str, data: bytes, content_type: str) -> UploadFile:
    return UploadFile(
        file=io.BytesIO(data),
        filename=name,
        headers=Headers({"content-type": content_type}),
    )


def _patch_generator(monkeypatch, answer="## 判断\n\n- 倾向 **固件降频**", error=None,
                     tool_calls=None, mcp_clients=None, captured=None,
                     finish_reason="", truncated=None):
    calls = []

    class FakeGenerator:
        def __init__(self, *args, **kwargs):
            if captured is not None:
                captured.append(kwargs)

        async def answer_with_tools(self, messages):
            calls.append(list(messages))
            if error:
                raise RuntimeError(error)
            self.last_finish_reason = finish_reason
            self.last_truncated = finish_reason == "length" if truncated is None else truncated
            return answer, list(tool_calls or [])

        async def answer(self, messages):
            text, _ = await self.answer_with_tools(messages)
            return text

    monkeypatch.setattr(reports_router, "FollowUpGenerator", FakeGenerator)
    monkeypatch.setattr(reports_router, "_load_ai_config", lambda db: CFG)
    monkeypatch.setattr(reports_router, "get_mcp_clients", lambda: list(mcp_clients or []))
    return calls


def _call(**overrides):
    kwargs = {
        "question": "请根据截图判断根因",
        "context": json.dumps(CONTEXT, ensure_ascii=False),
        "conversation_id": "",
        "history": "[]",
        "files": None,
        "db": None,
        "user": None,
    }
    kwargs.update(overrides)
    return asyncio.run(reports_router.followup_problem_summary(**kwargs))


def test_followup_sends_report_image_and_text_attachment(monkeypatch):
    calls = _patch_generator(monkeypatch)
    res = _call(
        question="请结合截图和日志判断根因",
        history=json.dumps([
            {"role": "user", "content": "之前的问题"},
            {"role": "assistant", "content": "之前的回答"},
        ], ensure_ascii=False),
        files=[
            _upload("shot.png", PNG_BYTES, "image/png"),
            _upload("event.log", b"2026-12-18 Event ID 37 CPU throttled", "text/plain"),
        ],
    )

    assert res["conversation_id"]
    assert res["answer"].startswith("## 判断")
    assert "<h3>判断</h3>" in res["html"]
    assert "<strong>固件降频</strong>" in res["html"]
    assert res["tool_calls"] == []
    assert res["mcp_available"] is False

    messages = calls[0]
    assert messages[0]["role"] == "system"
    assert "处理器固件限速降频" in messages[0]["content"]
    assert "固件电源策略限制" in messages[0]["content"]
    assert [m["role"] for m in messages[1:3]] == ["user", "assistant"]
    user_msg = messages[-1]
    assert user_msg["role"] == "user"
    assert isinstance(user_msg["content"], list)
    text_part = user_msg["content"][0]
    assert text_part["type"] == "text"
    assert "请结合截图和日志判断根因" in text_part["text"]
    assert "event.log" in text_part["text"]
    assert "Event ID 37" in text_part["text"]
    image_parts = [p for p in user_msg["content"] if p["type"] == "image_url"]
    assert len(image_parts) == 1
    assert image_parts[0]["image_url"]["url"].startswith("data:image/png;base64,")


def test_followup_session_retains_image_across_turns(monkeypatch):
    calls = _patch_generator(monkeypatch, answer="第一轮回答")
    first = _call(
        question="看这张图",
        files=[_upload("shot.png", PNG_BYTES, "image/png")],
    )
    cid = first["conversation_id"]
    assert cid

    calls2 = _patch_generator(monkeypatch, answer="第二轮回答")
    second = _call(
        question="那接下来怎么处理？",
        conversation_id=cid,
        history="[]",
    )
    assert second["conversation_id"] == cid
    messages = calls2[0]
    roles = [m["role"] for m in messages]
    assert roles == ["system", "user", "assistant", "user"]
    first_user_content = messages[1]["content"]
    assert any(p.get("type") == "image_url" for p in first_user_content)
    assert messages[2]["content"] == "第一轮回答"
    assert messages[-1]["content"] == "那接下来怎么处理？"


def test_followup_stale_conversation_id_rebuilds_from_history(monkeypatch):
    calls = _patch_generator(monkeypatch)
    res = _call(
        conversation_id="expired-session",
        history=json.dumps([
            {"role": "user", "content": "此前的问题"},
            {"role": "assistant", "content": "此前的回答"},
        ], ensure_ascii=False),
    )
    assert res["conversation_id"] != "expired-session"
    messages = calls[0]
    assert messages[1]["content"] == "此前的问题"
    assert messages[2]["content"] == "此前的回答"


def test_followup_isolates_conversation_by_owner(monkeypatch):
    calls = _patch_generator(monkeypatch, answer="回答")
    class User:
        def __init__(self, sub):
            self.sub = sub

    first = _call(user=User("alice"))
    second = _call(conversation_id=first["conversation_id"], user=User("bob"))
    assert second["conversation_id"] != first["conversation_id"]
    bob_messages = calls[-1]
    assert [m["role"] for m in bob_messages] == ["system", "user"]


def test_followup_passes_registered_mcp_clients_and_returns_tool_calls(monkeypatch):
    client = object()
    captured = []
    records = [{
        "id": "call_1", "server": "zabbix", "tool": "get_host_cpu",
        "arguments": {"host": "db-master"}, "result": "91.2%", "error": "", "duration_ms": 12,
    }]
    _patch_generator(
        monkeypatch, tool_calls=records, mcp_clients=[client], captured=captured,
    )
    res = _call()
    assert res["mcp_available"] is True
    assert res["tool_calls"] == records
    assert captured[0]["mcp_clients"] == [client]


def test_followup_exposes_finish_reason_truncation(monkeypatch):
    captured = []
    _patch_generator(monkeypatch, answer="半截回答", finish_reason="length", captured=captured)
    res = _call()
    assert res["truncated"] is True
    assert res["finish_reason"] == "length"
    assert res["truncated_reason"] == "model_length"
    assert res["history_truncated"] is False
    assert captured[0]["max_tokens"] >= followup.FOLLOWUP_MIN_MAX_TOKENS


def test_followup_marks_char_limit_truncation(monkeypatch):
    _patch_generator(monkeypatch, answer="0123456789")
    monkeypatch.setattr(reports_router, "MAX_ANSWER_CHARS", 5)
    res = _call()
    assert res["answer"] == "01234"
    assert res["truncated"] is True
    assert res["truncated_reason"] == "char_limit"
    assert res["finish_reason"] == ""


def test_followup_marks_history_truncation(monkeypatch):
    _patch_generator(monkeypatch)
    history = [
        {"role": "user" if i % 2 == 0 else "assistant", "content": f"消息 {i}"}
        for i in range(followup.MAX_HISTORY_MESSAGES + 1)
    ]
    res = _call(history=json.dumps(history, ensure_ascii=False))
    assert res["history_truncated"] is True


def test_followup_provider_error_mentions_vision_and_tools(monkeypatch):
    _patch_generator(
        monkeypatch, error="tools not supported", mcp_clients=[object()],
    )
    with pytest.raises(HTTPException) as exc:
        _call(files=[_upload("shot.png", PNG_BYTES, "image/png")])
    assert exc.value.status_code == 502
    assert "视觉" in exc.value.detail
    assert "工具调用" in exc.value.detail


def test_followup_provider_error_mentions_vision_for_images(monkeypatch):
    _patch_generator(monkeypatch, error="model does not support image_url")
    with pytest.raises(HTTPException) as exc:
        _call(files=[_upload("shot.png", PNG_BYTES, "image/png")])
    assert exc.value.status_code == 502
    assert "视觉" in exc.value.detail


@pytest.mark.parametrize("overrides,needle", [
    ({"question": "", "files": None}, "请输入追问内容或上传附件"),
    ({"files": [_upload("tool.exe", b"MZ...", "application/octet-stream")]}, "类型不支持"),
    ({"files": [_upload("fake.png", b"not an image", "image/png")]}, "格式无效"),
    ({"files": [_upload(f"{i}.log", b"log", "text/plain") for i in range(5)]}, "最多上传"),
])
def test_followup_rejects_invalid_inputs(monkeypatch, overrides, needle):
    _patch_generator(monkeypatch)
    with pytest.raises(HTTPException) as exc:
        _call(**overrides)
    assert exc.value.status_code == 400
    assert needle in exc.value.detail
