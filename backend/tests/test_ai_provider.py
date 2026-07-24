"""AIProvider 抽象与 AIAnalyzer 解耦测试。"""

import asyncio

from app.services.ai.provider import AIProvider, OpenAICompatibleProvider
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

        # analyze_suggestions -> list
        sug = await a.analyze_suggestions([
            {"id": 1, "severity": "警告", "host_name": "h", "check_name": "c",
             "current_value": "1", "unit": ""},
        ])
        assert isinstance(sug, list)
        assert sug and "id" in sug[0]

        # last_status -> dict 含 "ok"
        status = a.last_status()
        assert isinstance(status, dict) and "ok" in status

    asyncio.run(run())
