"""issue_service.build_recent_issues schema 单元测试（mock DB session）。"""

import asyncio
from types import SimpleNamespace

from app.services.issue_service import build_recent_issues
from app.models.models import InspectionResult, InspectionTask, InspectionSuggestion


class FakeQuery:
    def __init__(self, rows):
        self._rows = rows

    def join(self, *a, **k):
        return self

    def filter(self, *a, **k):
        return self

    def order_by(self, *a, **k):
        return self

    def limit(self, *a, **k):
        return self

    def distinct(self, *a, **k):
        return self

    def all(self):
        return self._rows


class FakeDB:
    def __init__(self, mapping):
        self._m = mapping

    def query(self, *models):
        return FakeQuery(self._m.get(models[0], []))


# 前端消费的完整字段集合
REQUIRED_FIELDS = {
    "id", "severity", "severity_label", "description", "host_name",
    "check_name", "current_value", "task_name", "task_id", "alert_count",
    "suggestion", "suggestion_source",
}


def test_build_recent_issues_schema():
    task = SimpleNamespace(template_name="模板A")
    # 两条同 (host, check) 记录 → 去重后 count=2，可通过 "仅出现1次" 过滤
    r1 = SimpleNamespace(id=1, host_name="h1", check_name="CPU", severity="warning",
                         current_value="85", unit="%", check_type="cpu_usage",
                         task_id=10, task=task)
    r2 = SimpleNamespace(id=2, host_name="h1", check_name="CPU", severity="warning",
                         current_value="85", unit="%", check_type="cpu_usage",
                         task_id=10, task=task)
    mapping = {
        InspectionResult: [r1, r2],
        InspectionTask: [],          # recent_tasks 为空 → 跳过 Zabbix 拉取
        InspectionSuggestion: [],    # 无 AI 缓存
    }
    db = FakeDB(mapping)
    user = SimpleNamespace(zabbix_token="tok")

    async def run():
        issues = await build_recent_issues(db, user, 20)
        assert isinstance(issues, list)
        assert issues, "应有至少一条聚合问题"
        for it in issues:
            missing = REQUIRED_FIELDS - set(it.keys())
            assert not missing, f"缺少字段: {missing}"
            assert it["alert_count"] >= 2
            assert it["suggestion_source"] in ("ai", "template")
            # 内部排序/去重辅助字段应已清理
            assert "_max_id" not in it

    asyncio.run(run())
