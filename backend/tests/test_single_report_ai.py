"""单次巡检 AI 概览与异步问题建议链路测试。"""

import asyncio
import json
from datetime import datetime
from types import SimpleNamespace

from app.models.models import InspectionResult, InspectionSuggestion, Severity
from app.services.ai import overview as ov
from app.services.ai import tasks as ai_tasks
from app.services.report_service import ReportService


class FakeDB:
    def __init__(self, result_rows=None, suggestion_batches=None):
        self._result_rows = result_rows or []
        self._suggestion_batches = list(suggestion_batches or [])
        self.added = []
        self.committed = 0
        self.closed = False

    def query(self, model):
        if model is InspectionResult:
            return FakeQuery(self._result_rows)
        if model is InspectionSuggestion:
            rows = self._suggestion_batches.pop(0) if self._suggestion_batches else []
            return FakeQuery(rows)
        return FakeQuery([])

    def add(self, obj):
        self.added.append(obj)

    def commit(self):
        self.committed += 1

    def rollback(self):
        pass

    def close(self):
        self.closed = True

    def refresh(self, obj):
        pass


class FakeQuery:
    def __init__(self, rows):
        self._rows = rows

    def filter(self, *a, **k):
        return self

    def all(self):
        return list(self._rows)


def _task(**kw):
    base = dict(
        id=1, template_id=1, template_name="核心巡检", status="completed",
        trigger_type="manual", started_at=datetime(2026, 9, 14, 10, 0),
        finished_at=datetime(2026, 9, 14, 10, 2), duration_seconds=120.0,
        overall_score=85.0, total_hosts=2, total_checks=4,
        healthy_count=3, warning_count=1, error_count=0, critical_count=0,
        ai_overview=None, error_message=None, template=None,
    )
    base.update(kw)
    return SimpleNamespace(**base)


def _result(**kw):
    base = dict(
        id=1, task_id=1, host_id=1, host_name="web-01", host_ip="10.0.0.1",
        check_type="cpu_usage", check_name="CPU 使用率", item_key="system.cpu.util",
        item_id=101, instance=None, current_value="45", raw_value=45.0, unit="%",
        severity=Severity.HEALTHY, warning_threshold="gt 80", error_threshold="gt 90",
        checked_at=datetime(2026, 9, 14, 10, 1), triggered_at=datetime(2026, 9, 14, 10, 1),
        is_resolved=False, duration_hours=0.0, has_anomaly=False, trend_deviation=None,
        trend_value=None, anomaly_detail=None,
    )
    base.update(kw)
    return SimpleNamespace(**base)


def _cfg(**kw):
    base = dict(
        api_url="http://ai.local/v1", api_key="k", model="m",
        timeout=5, max_tokens=600, temperature=0.2,
        prompt_overview="", use_overview=True, use_suggestions=True,
    )
    base.update(kw)
    return base


def test_overview_static_when_ai_disabled(monkeypatch):
    monkeypatch.setattr(ov, "load_ai_config", lambda db: None)
    db = FakeDB()
    task = _task()
    html = asyncio.run(ov.generate_task_overview(db, task, [_result()]))
    assert "静态概览" in html
    assert task.ai_overview == html
    assert db.committed == 1


def test_overview_ignores_analyzer_failure(monkeypatch):
    monkeypatch.setattr(ov, "load_ai_config", lambda db: _cfg())

    class FailAnalyzer:
        def __init__(self, *a, **k):
            pass

        async def analyze(self, *a, **k):
            return "<p>AI 分析暂不可用，请检查 AI 配置或稍后重试。</p>"

        def last_status(self):
            return {"ok": False}

    monkeypatch.setattr("app.services.ai_analyzer.AIAnalyzer", FailAnalyzer)
    db = FakeDB()
    task = _task()
    html = asyncio.run(ov.generate_task_overview(db, task, [_result()]))
    assert "静态概览" in html
    assert "AI 分析暂不可用，请检查 AI 配置" not in html
    assert task.ai_overview == html


def test_overview_stores_ai_html_on_success(monkeypatch):
    monkeypatch.setattr(ov, "load_ai_config", lambda db: _cfg())

    class OkAnalyzer:
        def __init__(self, *a, **k):
            pass

        async def analyze(self, *a, **k):
            return "<h3>AI 结论</h3><p>整体平稳。</p>"

        def last_status(self):
            return {"ok": True}

    monkeypatch.setattr("app.services.ai_analyzer.AIAnalyzer", OkAnalyzer)
    db = FakeDB()
    task = _task()
    html = asyncio.run(ov.generate_task_overview(db, task, [_result()]))
    assert html == "<h3>AI 结论</h3><p>整体平稳。</p>"
    assert task.ai_overview == html


def test_single_report_html_and_json_include_ai_overview():
    task = _task(ai_overview="<p>AI 生成的概览</p>")
    results = [_result()]
    html = ReportService().generate_html(task, results)
    assert "AI 生成的概览" in html
    assert "分析摘要" in html

    legacy = _task(ai_overview=None)
    legacy_html = ReportService().generate_html(legacy, results)
    assert "静态概览" in legacy_html
    assert "AI 生成的概览" not in legacy_html

    data = json.loads(ReportService().generate_json(task, results))
    assert data["ai_overview"] == "<p>AI 生成的概览</p>"


def _suggestion_result():
    return SimpleNamespace(
        id=11, host_name="web-01", check_name="CPU 使用率",
        current_value="95", unit="%", severity=SimpleNamespace(value="warning"),
    )


class _FakeGenerator:
    instances = []
    result = {"summary": "检查 CPU 占用进程", "risk_level": "high",
              "key_findings": [], "recommendations": ["定位高占用进程"]}

    def __init__(self, *a, **k):
        self.calls = 0
        _FakeGenerator.instances.append(self)

    async def generate_one(self, problem):
        self.calls += 1
        return _FakeGenerator.result


def _setup_suggestions(monkeypatch, db, cfg=None, generator=None):
    _FakeGenerator.instances = []
    monkeypatch.setattr(ai_tasks, "SessionLocal", lambda: db)
    monkeypatch.setattr(ai_tasks, "load_ai_config", lambda session: cfg or _cfg())
    monkeypatch.setattr(ai_tasks, "BriefSuggestionGenerator", generator or _FakeGenerator)


def test_suggestions_skipped_when_ai_disabled(monkeypatch):
    db = FakeDB(result_rows=[_suggestion_result()])
    _setup_suggestions(monkeypatch, db, cfg=None)
    monkeypatch.setattr(ai_tasks, "load_ai_config", lambda session: None)
    asyncio.run(ai_tasks.enqueue_task_suggestions(1))
    assert not db.added
    assert db.committed == 0
    assert db.closed is True


def test_suggestions_failure_does_not_write(monkeypatch):
    class FailGenerator(_FakeGenerator):
        async def generate_one(self, problem):
            return None

    db = FakeDB(result_rows=[_suggestion_result()], suggestion_batches=[[], []])
    _setup_suggestions(monkeypatch, db, generator=FailGenerator)
    asyncio.run(ai_tasks.enqueue_task_suggestions(1))
    assert not db.added
    assert db.committed == 0
    assert db.closed is True


def test_suggestions_write_ai_source(monkeypatch):
    db = FakeDB(result_rows=[_suggestion_result()], suggestion_batches=[[], []])
    _setup_suggestions(monkeypatch, db)
    asyncio.run(ai_tasks.enqueue_task_suggestions(1))
    assert len(db.added) == 1
    row = db.added[0]
    assert row.result_id == 11
    assert row.source == "ai"
    assert row.suggestion == "检查 CPU 占用进程"
    assert db.committed == 1
    assert db.closed is True


def test_suggestions_never_overwrite_template(monkeypatch):
    existing = SimpleNamespace(result_id=11, source="template",
                               suggestion="模板建议", detail_json=None,
                               generated_at=datetime.now())
    db = FakeDB(result_rows=[_suggestion_result()], suggestion_batches=[[existing], [existing]])
    _setup_suggestions(monkeypatch, db)
    asyncio.run(ai_tasks.enqueue_task_suggestions(1))
    assert not _FakeGenerator.instances
    assert not db.added
    assert existing.suggestion == "模板建议"
    assert existing.source == "template"
    assert db.committed == 0
    assert db.closed is True


def test_suggestions_update_existing_ai_row(monkeypatch):
    existing = SimpleNamespace(result_id=11, source="ai",
                               suggestion="旧建议", detail_json={"summary": "旧建议"},
                               generated_at=datetime.now())
    db = FakeDB(result_rows=[_suggestion_result()], suggestion_batches=[[existing], [existing]])
    _setup_suggestions(monkeypatch, db)
    asyncio.run(ai_tasks.enqueue_task_suggestions(1))
    assert existing.source == "ai"
    assert existing.suggestion == "检查 CPU 占用进程"
    assert existing.detail_json["summary"] == "检查 CPU 占用进程"
    assert db.committed == 1
