"""故障分析「查看汇总」整体分析：契约、端点与失败降级测试。"""

import asyncio

import pytest
from fastapi import HTTPException

from app.routers.reports import ai as reports_router
from app.services.ai import contract, tasks

CFG = {
    "api_url": "http://ai.test/v1",
    "api_key": "test-key",
    "model": "test-model",
    "timeout": 30,
    "max_tokens": 600,
    "temperature": 0.2,
}


def _req(n: int = 2):
    items = []
    for i in range(n):
        items.append(reports_router.ProblemSummaryItem(
            source="patrol" if i % 2 == 0 else "zabbix",
            title=f"问题{i}",
            level="crit" if i % 2 == 0 else "warn",
            level_label="严重" if i % 2 == 0 else "警告",
            hosts=f"host-{i}",
            value="100%",
            context="上下文",
            time="2026-12-17 10:00",
        ))
    return reports_router.ProblemSummaryReq(problems=items)


def test_summary_contract_normalizes_and_stats():
    problems = [
        contract.normalize_summary_problem({
            "source": "patrol", "title": "  CPU  使用率过高 ", "level": "crit",
            "level_label": "严重", "hosts": "h1", "value": "99%", "context": "x", "time": "t",
        }),
        contract.normalize_summary_problem({
            "source": "zabbix", "title": "磁盘空间不足", "level": "warn",
            "hosts": "h2", "value": "×3", "context": "x", "time": "t",
        }),
        contract.normalize_summary_problem({"source": "unknown", "title": "未知", "level": "bad"}),
    ]
    assert problems[0]["title"] == "CPU 使用率过高"
    assert problems[0]["source"] == "patrol"
    assert problems[1]["level_label"] == contract.SUMMARY_LEVEL_LABELS["warn"]
    assert problems[2]["source"] == "patrol" and problems[2]["level"] == "info"
    stats = contract.summarize_problem_stats(problems)
    assert stats["total"] == 3
    assert stats["by_level"] == {"crit": 1, "high": 0, "warn": 1, "info": 1}
    assert stats["by_source"] == {"patrol": 2, "zabbix": 1}


def test_summary_messages_require_aggregate_not_list():
    problems = [contract.normalize_summary_problem({"title": "问题A", "level": "crit"})]
    stats = contract.summarize_problem_stats(problems)
    system_prompt, user_prompt = contract.build_summary_messages(problems, stats)
    assert "不要输出问题清单" in user_prompt
    assert "问题A" in user_prompt
    assert "不要输出 JSON" in system_prompt
    assert "风险等级：<等级>" in system_prompt
    assert "故障链分析" in system_prompt and "处置建议" in system_prompt


def test_summary_input_groups_large_problem_list():
    problems = [
        contract.normalize_summary_problem({
            "source": "zabbix", "title": "CPU 使用率过高" if i % 2 else "磁盘空间不足",
            "level": "crit" if i % 3 == 0 else "warn",
            "hosts": f"host-{i}", "value": f"{90 + i}%", "context": "核心业务",
            "time": f"2026-12-17 10:{i:02d}",
        })
        for i in range(180)
    ]
    grouped = contract.aggregate_summary_problems(problems)
    assert len(grouped) <= contract.MAX_SUMMARY_INPUT_GROUPS
    assert sum(item["count"] for item in grouped) == 180
    assert all("host-" in item["hosts"] for item in grouped)
    assert all("条" in item["value"] for item in grouped)
    system_prompt, user_prompt = contract.build_summary_messages(
        problems, contract.summarize_problem_stats(problems)
    )
    assert "聚合说明" in user_prompt
    assert "原始问题数" in user_prompt
    assert "实际传入" in user_prompt
    assert "必须完整输出以上五个章节" in system_prompt


def test_summary_endpoint_success(monkeypatch):
    captured = {}

    class FakeGenerator:
        def __init__(self, *args, **kwargs):
            captured["init"] = args

        async def generate(self, problems, stats):
            captured["problems"] = problems
            captured["stats"] = stats
            return {
                "summary": "多个核心问题指向资源瓶颈，优先处理高风险项。",
                "risk_level": "high",
                "key_findings": ["共性问题指向资源瓶颈"],
                "recommendations": ["优先扩容并复核告警"],
            }

    monkeypatch.setattr(reports_router, "_load_ai_config", lambda db: CFG)
    monkeypatch.setattr(reports_router, "OverallSummaryGenerator", FakeGenerator)
    res = asyncio.run(reports_router.summarize_problems(_req(2), db=None, user=None))
    assert res["suggestion"].startswith("多个核心问题")
    assert res["detail"]["risk_level"] == "high"
    assert res["stats"]["total"] == 2
    assert captured["stats"]["by_source"] == {"patrol": 1, "zabbix": 1}
    assert len(captured["problems"]) == 2
    assert "<h3>一、故障概览</h3>" in res["html"]
    assert "<li>共性问题指向资源瓶颈</li>" in res["html"]


def test_summary_endpoint_rejects_empty(monkeypatch):
    monkeypatch.setattr(reports_router, "_load_ai_config", lambda db: CFG)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(reports_router.summarize_problems(reports_router.ProblemSummaryReq(problems=[]), db=None, user=None))
    assert exc.value.status_code == 400


def test_summary_endpoint_rejects_too_many(monkeypatch):
    monkeypatch.setattr(reports_router, "_load_ai_config", lambda db: CFG)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(reports_router.summarize_problems(_req(contract.MAX_SUMMARY_PROBLEMS + 1), db=None, user=None))
    assert exc.value.status_code == 400


def test_summary_endpoint_ai_disabled(monkeypatch):
    monkeypatch.setattr(reports_router, "_load_ai_config", lambda db: None)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(reports_router.summarize_problems(_req(1), db=None, user=None))
    assert exc.value.status_code == 400


def test_summary_endpoint_bad_ai_response(monkeypatch):
    class FakeGenerator:
        def __init__(self, *args, **kwargs):
            pass

        async def generate(self, problems, stats):
            return None

    monkeypatch.setattr(reports_router, "_load_ai_config", lambda db: CFG)
    monkeypatch.setattr(reports_router, "OverallSummaryGenerator", FakeGenerator)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(reports_router.summarize_problems(_req(1), db=None, user=None))
    assert exc.value.status_code == 502


def test_overall_generator_degrades_on_provider_error(monkeypatch):
    class BrokenProvider:
        def __init__(self, *args, **kwargs):
            pass

        async def chat_completion(self, *args, **kwargs):
            raise RuntimeError("network down")

    monkeypatch.setattr(tasks, "OpenAICompatibleProvider", BrokenProvider)
    gen = tasks.OverallSummaryGenerator(**{k: CFG[k] for k in ("api_url", "api_key", "model", "timeout", "max_tokens", "temperature")})
    problems = [contract.normalize_summary_problem({"title": "问题A", "level": "crit"})]
    assert asyncio.run(gen.generate(problems, contract.summarize_problem_stats(problems))) is None


def test_summary_report_accepts_raw_markdown():
    report = (
        "风险等级：high\n\n"
        "## 一、故障概览\n\n核心数据库存在容量风险。\n\n"
        "## 二、故障链分析\n\n1. 根因 → 传导路径 → 影响面"
    )
    detail = contract.parse_summary_report(report)
    assert detail["risk_level"] == "high"
    assert detail["summary"] == "核心数据库存在容量风险。"
    assert detail["report_markdown"].startswith("## 一、故障概览")
    assert "风险等级" not in detail["report_markdown"]
    assert contract.build_summary_markdown(detail) == detail["report_markdown"]


def test_summary_report_normalizes_missing_spaces_and_bold_headings():
    report = "**一、故障概览**\n\n整体态势。\n\n##二、故障链分析\n\n1.采集链路共性根因：Agent 批量异常。"
    detail = contract.parse_summary_report(report)
    md = detail["report_markdown"]
    assert md.startswith("## 一、故障概览")
    assert "## 二、故障链分析" in md
    assert "1. 采集链路共性根因" in md


def test_summary_report_salvages_malformed_json():
    raw = (
        '{"summary"："6台主机采集链路失效，整体风险偏高。",'
        '"risk_level"："high",'
        '"report_markdown"："##一、故障概览\n\n当前 7 条活跃告警集中于主机群。\n\n'
        '##二、故障链分析\n\n1.采集链路共性根因：Agent 批量异常。"}'
    )
    detail = contract.parse_summary_report(raw)
    assert detail["risk_level"] == "high"
    assert detail["summary"] == "6台主机采集链路失效，整体风险偏高。"
    md = detail["report_markdown"]
    assert '{"summary"' not in md
    assert md.startswith("## 一、故障概览")
    assert "## 二、故障链分析" in md
    assert "1. 采集链路共性根因" in md


def test_summary_endpoint_renders_malformed_report_as_html(monkeypatch):
    raw = (
        '{"summary"："6台主机采集链路失效，整体风险偏高。",'
        '"risk_level"："high",'
        '"report_markdown"："##一、故障概览\n\n当前 7 条活跃告警集中于主机群。\n\n'
        '##二、故障链分析\n\n1.采集链路共性根因：Agent 批量异常。"}'
    )

    class FakeGenerator:
        def __init__(self, *args, **kwargs):
            pass

        async def generate(self, problems, stats):
            return contract.parse_summary_report(raw)

    monkeypatch.setattr(reports_router, "_load_ai_config", lambda db: CFG)
    monkeypatch.setattr(reports_router, "OverallSummaryGenerator", FakeGenerator)
    res = asyncio.run(reports_router.summarize_problems(_req(2), db=None, user=None))
    assert res["detail"]["risk_level"] == "high"
    assert res["suggestion"].startswith("6台主机")
    assert "<h3>一、故障概览</h3>" in res["html"]
    assert "<h3>二、故障链分析</h3>" in res["html"]
    assert '{"summary"' not in res["html"]


def test_overall_generator_accepts_direct_markdown(monkeypatch):
    seen = {}

    class FakeProvider:
        last_finish_reason = ""

        def __init__(self, *args, **kwargs):
            pass

        async def chat_completion(self, messages, **kwargs):
            seen["messages"] = messages
            seen["kwargs"] = kwargs
            return (
                "风险等级：high\n\n"
                "##一、故障概览\n\n整体态势。\n\n"
                "##二、故障链分析\n\n1.根因 → 传导路径 → 影响面"
            )

    monkeypatch.setattr(tasks, "OpenAICompatibleProvider", FakeProvider)
    gen = tasks.OverallSummaryGenerator(**{k: CFG[k] for k in ("api_url", "api_key", "model", "timeout", "max_tokens", "temperature")})
    problems = [contract.normalize_summary_problem({"title": "问题A", "level": "crit"})]
    detail = asyncio.run(gen.generate(problems, contract.summarize_problem_stats(problems)))
    assert detail["risk_level"] == "high"
    assert detail["summary"] == "整体态势。"
    assert "故障链分析" in detail["report_markdown"]
    assert contract.build_summary_markdown(detail).startswith("## 一、故障概览")
    assert "不要输出 JSON" in seen["messages"][0]["content"]
    assert "不要输出问题清单" in seen["messages"][1]["content"]
    assert seen["kwargs"]["max_tokens"] >= tasks.SUMMARY_MIN_MAX_TOKENS
    assert detail["truncated"] is False
    assert detail["finish_reason"] == ""


def test_overall_generator_marks_length_truncation_and_continues(monkeypatch):
    seen = {}

    class FakeProvider:
        last_finish_reason = "length"

        def __init__(self, *args, **kwargs):
            pass

        async def chat_completion(self, messages, **kwargs):
            seen["messages"] = messages
            seen["kwargs"] = kwargs
            return "## 三、影响范围\n\n继续补全的内容"

    monkeypatch.setattr(tasks, "OpenAICompatibleProvider", FakeProvider)
    gen = tasks.OverallSummaryGenerator(**{k: CFG[k] for k in ("api_url", "api_key", "model", "timeout", "max_tokens", "temperature")})
    problems = [contract.normalize_summary_problem({"title": "问题A", "level": "crit"})]
    previous = "风险等级：high\n\n## 一、故障概览\n\n已有内容"
    detail = asyncio.run(gen.generate(
        problems, contract.summarize_problem_stats(problems), continue_from=previous,
    ))
    assert detail["truncated"] is True
    assert detail["finish_reason"] == "length"
    assert detail["truncated_reason"] == "model_length"
    assert detail["report_markdown"].startswith("## 一、故障概览")
    assert "继续补全的内容" in detail["report_markdown"]
    assert seen["messages"][1]["role"] == "user"
    assert seen["messages"][2] == {"role": "assistant", "content": previous}
    assert "继续输出" in seen["messages"][3]["content"]
    assert seen["kwargs"]["max_tokens"] >= tasks.SUMMARY_MIN_MAX_TOKENS


def test_summary_endpoint_passes_continue_from(monkeypatch):
    captured = {}

    class FakeGenerator:
        def __init__(self, *args, **kwargs):
            captured["max_tokens"] = kwargs.get("max_tokens")

        async def generate(self, problems, stats, continue_from=""):
            captured["continue_from"] = continue_from
            return {
                "summary": "续写完成。",
                "risk_level": "high",
                "report_markdown": "## 一、故障概览\n\n续写完成。",
                "truncated": False,
                "finish_reason": "stop",
            }

    monkeypatch.setattr(reports_router, "_load_ai_config", lambda db: CFG)
    monkeypatch.setattr(reports_router, "OverallSummaryGenerator", FakeGenerator)
    req = _req(1)
    req.continue_from = "## 一、故障概览\n\n旧内容"
    res = asyncio.run(reports_router.summarize_problems(req, db=None, user=None))
    assert captured["continue_from"] == req.continue_from
    assert captured["max_tokens"] >= tasks.SUMMARY_MIN_MAX_TOKENS
    assert res["truncated"] is False
    assert res["finish_reason"] == "stop"
    assert res["suggestion"] == "续写完成。"
