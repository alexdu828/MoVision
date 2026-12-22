"""巡检引擎趋势风险落库集成测试。"""

import asyncio
from datetime import datetime

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models.models import (
    InspectionResult, InspectionTask, InspectionTemplate, Severity, TrendRisk,
)
from app.services.inspector import InspectionEngine


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)

    @event.listens_for(engine, "connect")
    def _attach(conn, _):
        cur = conn.cursor()
        cur.execute("ATTACH DATABASE ':memory:' AS public")
        cur.close()

    Base.metadata.create_all(engine, tables=[
        InspectionTemplate.__table__, InspectionTask.__table__,
        InspectionResult.__table__, TrendRisk.__table__,
    ])
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


def test_engine_run_persists_trend_risk_with_provenance(db):
    template = InspectionTemplate(id=1, name="核心系统", weight_config=None)
    engine = InspectionEngine("token", api_url="http://zabbix")

    async def fake_checks(_template, _task):
        r = InspectionResult(
            task_id=_task.id,
            host_id=10, host_name="db-01", host_ip="10.0.0.1",
            check_type="disk_usage", check_name="磁盘使用率",
            item_key="vfs.fs.size[/,pused]", item_id=101, instance="/",
            current_value="92", raw_value=92.0, unit="%",
            severity=Severity.WARNING, checked_at=datetime.now(),
        )
        r._trend_analysis = {
            "trend_type": "capacity_exhaustion", "trend_label": "容量耗尽",
            "risk_level": "critical", "current": 92.0, "threshold": 80.0,
            "forecast_value": 96.5, "timeleft_days": 4.0,
            "source": "zabbix_native", "algorithm": "timeleft",
            "native_function": "timeleft", "fallback_reason": None,
            "confidence": 0.9, "backtest_mape": None, "data_points": 30,
            "quality": {"completeness": 1.0, "sufficient": True},
            "details": {"raw": {"value": 96.5}},
        }
        return [r]

    engine._execute_checks = fake_checks
    task = asyncio.run(engine.run(template, db, trigger_type="manual"))
    assert task.status.value == "completed"
    rows = db.query(TrendRisk).all()
    assert len(rows) == 1
    row = rows[0]
    assert row.task_id == task.id and row.trend_type == "capacity_exhaustion"
    assert row.risk_level == "critical"
    assert row.source == "zabbix_native" and row.native_function == "timeleft"
    assert row.timeleft_days == 4.0 and row.confidence == 0.9
