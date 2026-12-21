"""巡检明细 Excel 导出测试：设备行 × 检查项两级表头 + 多实例展开。"""

import io
import time
from datetime import datetime
from types import SimpleNamespace
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from app.models.models import (
    InspectionResult, InspectionTask, InspectionTemplate, Severity, TaskStatus,
)
from app.routers.auth import get_current_user
from app.schemas.auth import TokenPayload
from app.services.inspection_export_service import (
    _worst_severity, build_inspection_workbook, inspection_export_filename,
)


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _attach(conn, _):
        cur = conn.cursor()
        cur.execute("ATTACH DATABASE ':memory:' AS public")
        cur.close()

    Base.metadata.create_all(
        engine,
        tables=[
            InspectionTemplate.__table__,
            InspectionTask.__table__,
            InspectionResult.__table__,
        ],
    )
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


@pytest.fixture()
def client(db):
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: TokenPayload(
        sub="tester", exp=int(time.time()) + 3600, role="admin")
    yield TestClient(app)
    app.dependency_overrides.clear()


def _result(**kw):
    base = dict(
        host_ip="10.0.0.1",
        check_type="disk_usage",
        check_name="磁盘使用率",
        item_key="vfs.fs.size[/,pused]",
        instance=None,
        current_value="50",
        raw_value=50.0,
        unit="%",
        severity=Severity.HEALTHY,
        warning_threshold="> 80",
        error_threshold="> 90",
        has_anomaly=False,
        anomaly_detail=None,
    )
    base.update(kw)
    return InspectionResult(**base)


def _seed_export_data(db):
    template = InspectionTemplate(
        name="VDI 测试模板",
        host_group_ids=[],
        checks=[
            {
                "type": "cpu_usage", "name": "CPU 使用率", "item_key": "system.cpu.util",
                "unit": "%", "warning": {"operator": "gt", "value": 80},
                "error": {"operator": "gt", "value": 90}, "enabled": True,
            },
            {
                "type": "disk_usage", "name": "磁盘使用率", "item_key": "vfs.fs.size[/,pused]",
                "unit": "%", "matched_items": ["/", "/data"],
                "warning": {"operator": "gt", "value": 80},
                "error": {"operator": "gt", "value": 90}, "enabled": True,
            },
            {
                "type": "memory_usage", "name": "已禁用项", "item_key": "vm.memory.util",
                "unit": "%", "enabled": False,
            },
        ],
    )
    db.add(template)
    db.flush()
    task = InspectionTask(
        template_id=template.id,
        template_name=template.name,
        status=TaskStatus.COMPLETED,
        trigger_type="test",
        started_at=datetime(2026, 12, 20, 10, 0, 0),
        finished_at=datetime(2026, 12, 20, 10, 0, 2),
        total_hosts=2,
        total_checks=5,
        overall_score=80.0,
    )
    db.add(task)
    db.flush()

    # 故意先加 host-10，验证导出按设备名称自然排序为 host-2、host-10
    rows = [
        _result(
            task_id=task.id, host_id=10, host_name="host-10", host_ip="10.0.0.10",
            check_type="cpu_usage", check_name="CPU 使用率", item_key="system.cpu.util",
            current_value="N/A (监控项不存在)", raw_value=None, unit="",
            severity=Severity.UNKNOWN, warning_threshold="", error_threshold="",
        ),
        # 旧数据仅 check_name 带实例后缀，instance 为空时仍应归并到 "/" 列
        _result(
            task_id=task.id, host_id=10, host_name="host-10", host_ip="10.0.0.10",
            check_name="磁盘使用率 · /", instance=None, current_value="30",
            severity=Severity.HEALTHY,
        ),
        _result(
            task_id=task.id, host_id=2, host_name="host-2", host_ip="10.0.0.2",
            check_type="cpu_usage", check_name="CPU 使用率", item_key="system.cpu.util",
            current_value="45", severity=Severity.HEALTHY,
        ),
        _result(
            task_id=task.id, host_id=2, host_name="host-2", host_ip="10.0.0.2",
            check_name="磁盘使用率 · /", instance="/", current_value="85",
            severity=Severity.WARNING,
        ),
        _result(
            task_id=task.id, host_id=2, host_name="host-2", host_ip="10.0.0.2",
            check_name="磁盘使用率 · /data", instance="/data", current_value="40",
            severity=Severity.HEALTHY,
        ),
    ]
    db.add_all(rows)
    db.commit()
    return task


def test_export_detail_matrix_two_level_header(client, db):
    task = _seed_export_data(db)

    resp = client.get(f"/api/v1/inspections/tasks/{task.id}/export")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    cd = resp.headers["content-disposition"]
    assert "filename*=UTF-8''" in cd
    filename = unquote(cd.split("filename*=UTF-8''", 1)[1])
    assert filename == "巡检预览明细_VDI 测试模板_20261220_100000.xlsx"

    wb = load_workbook(io.BytesIO(resp.content))
    assert wb.sheetnames == ["设备明细", "指标配置", "异常明细"]

    ws = wb["设备明细"]
    assert [ws.cell(1, c).value for c in range(1, 7)] == [
        "设备名称", "IP", "设备评分", "CPU 使用率", "磁盘使用率", None,
    ]
    # 单指标检查项纵向合并；多实例检查项第一行合并、第二行展开实例列
    merged = {str(rng) for rng in ws.merged_cells.ranges}
    assert {"A1:A2", "B1:B2", "C1:C2", "D1:D2", "E1:F1"} <= merged
    assert ws["E2"].value == "/"
    assert ws["F2"].value == "/data"

    # 设备行：按名称自然升序，每台设备一行
    assert ws["A3"].value == "host-2"
    assert ws["A4"].value == "host-10"
    assert ws["D3"].value == "45%"
    assert ws["E3"].value == "85%"
    assert ws["F3"].value == "40%"
    assert ws["D4"].value == "N/A (监控项不存在)"
    assert ws["E4"].value == "30%"
    # host-10 缺少 /data 实例：保持矩阵列对齐，输出占位
    assert ws["F4"].value == "—"
    assert ws.max_row == 4
    assert all(c.value != "已禁用项" for row in ws.iter_rows() for c in row)

    cfg = wb["指标配置"]
    cfg_rows = [[c.value for c in row] for row in cfg.iter_rows(min_row=2)]
    assert [row[0] for row in cfg_rows] == ["CPU 使用率", "磁盘使用率", "磁盘使用率"]
    assert [row[1] for row in cfg_rows] == ["—", "/", "/data"]
    assert cfg_rows[1][2:] == ["disk_usage", "vfs.fs.size[/,pused]", "%", "> 80", "> 90"]

    abn = wb["异常明细"]
    abn_rows = [[c.value for c in row] for row in abn.iter_rows(min_row=2)]
    assert [(r[0], r[1], r[2], r[3], r[6]) for r in abn_rows] == [
        ("host-2", "10.0.0.2", "磁盘使用率", "/", "告警"),
        ("host-10", "10.0.0.10", "CPU 使用率", "—", "未知"),
    ]


def test_export_detail_404(client):
    resp = client.get("/api/v1/inspections/tasks/99999/export")
    assert resp.status_code == 404


def test_worst_severity_matches_unified_aggregation():
    def result(severity):
        return SimpleNamespace(severity=severity)

    assert _worst_severity([]) == "unknown"
    assert _worst_severity([result(Severity.HEALTHY)]) == "healthy"
    assert _worst_severity([
        result(Severity.HEALTHY), result(Severity.UNKNOWN),
    ]) == "unknown"
    assert _worst_severity([
        result(Severity.UNKNOWN), result(Severity.WARNING),
    ]) == "warning"
    assert _worst_severity([
        result(Severity.WARNING), result(Severity.CRITICAL),
    ]) == "critical"


def test_build_workbook_without_template_uses_result_names_and_filename():
    task = SimpleNamespace(
        template_name="临时模板",
        trigger_type="manual",
        started_at=datetime(2026, 12, 20, 8, 30, 0),
        finished_at=None,
        created_at=None,
    )
    results = [
        SimpleNamespace(
            host_id=1, host_name="web-01", host_ip="10.0.0.1",
            check_type="disk_usage", check_name="磁盘使用率 · /", item_key="k",
            instance="/", current_value="51", unit="%", severity=Severity.HEALTHY,
            warning_threshold="> 80", error_threshold="> 90",
            has_anomaly=False, anomaly_detail=None,
        ),
    ]
    assert inspection_export_filename(task) == "巡检明细_临时模板_20261220_083000.xlsx"
    content = build_inspection_workbook(task, results, None)
    ws = load_workbook(io.BytesIO(content))["设备明细"]
    assert ws["D1"].value == "磁盘使用率\n/"
    assert ws["D3"].value == "51%"
