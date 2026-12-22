"""趋势风险查询 API 与报告 PDF 导出兜底测试。"""

import time
from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from app.models.models import DigestReport, TrendRisk
from app.routers.auth import get_current_user
from app.schemas.auth import TokenPayload


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)

    @event.listens_for(engine, "connect")
    def _attach(conn, _):
        cur = conn.cursor()
        cur.execute("ATTACH DATABASE ':memory:' AS public")
        cur.close()

    Base.metadata.create_all(engine, tables=[TrendRisk.__table__, DigestReport.__table__])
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


def test_trend_risks_api_returns_provenance(client, db):
    db.add(TrendRisk(
        task_id=7, template_id=1, template_name="核心模板", host_id=10,
        host_name="db-01", host_ip="10.0.0.1", check_type="disk_usage",
        check_name="磁盘使用率", item_id=101, item_key="vfs.fs.size[/,pused]",
        instance="/", trend_type="capacity_exhaust", trend_label="容量耗尽",
        risk_level="warning", current_value=82.0, threshold=80.0,
        forecast_value=90.0, timeleft_days=14.0, source="zabbix_native",
        algorithm="timeleft", native_function="timeleft", confidence=0.9,
        data_points=30, quality={"complete": True},
    ))
    db.add(TrendRisk(
        task_id=8, host_name="web-01", trend_type="cpu_spike",
        trend_label="CPU 突增", risk_level="critical", source="local",
        algorithm="linear", fallback_reason="Zabbix 原生函数 timeleft 不可用",
        confidence=0.6, data_points=20,
    ))
    db.commit()

    resp = client.get("/api/v1/trends/risks")
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] == 2
    first = next(i for i in data["items"] if i["host_name"] == "db-01")
    assert first["source"] == "zabbix_native"
    assert first["native_function"] == "timeleft"
    assert first["confidence"] == 0.9

    filtered = client.get("/api/v1/trends/risks?task_id=8&risk_level=critical")
    assert filtered.status_code == 200
    items = filtered.json()["items"]
    assert len(items) == 1 and items[0]["fallback_reason"]


def test_digest_pdf_export_returns_a4_pdf(client, db):
    now = datetime(2026, 9, 14, 8, 0)
    d = DigestReport(
        period_type="weekly", plan_id=0, date_start=now - timedelta(days=7),
        date_end=now, biz_date=date(2026, 9, 7),
        report_html="<html><body><h1>综合巡检周报</h1><p>健康 score 92</p></body></html>",
    )
    db.add(d)
    db.commit()

    resp = client.get(f"/api/v1/digests/{d.id}/export-pdf")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("application/pdf")
    assert "attachment" in resp.headers["content-disposition"]
    body = resp.content
    assert body.startswith(b"%PDF-")
    assert b"/MediaBox [0 0 595 842]" in body
    assert b"Page 1 / 1" in body
