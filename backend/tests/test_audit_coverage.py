"""P1：关键操作审计覆盖与角色权限测试。"""
import time
from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from app.models.models import AuditLog, DigestReport, InspectionTask, TaskStatus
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

    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


def _client(db, role="admin"):
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: TokenPayload(
        sub=f"{role}-user", exp=int(time.time()) + 3600, role=role)
    return TestClient(app)


@pytest.fixture(autouse=True)
def _clear_overrides():
    yield
    app.dependency_overrides.clear()


def _actions(db):
    return [a.action for a in db.query(AuditLog).order_by(AuditLog.id).all()]


def test_plan_group_mutations_are_audited(db):
    client = _client(db, "admin")
    r = client.post("/api/v1/plan-groups", json={"name": "网络组", "description": "x"})
    assert r.status_code == 201
    gid = r.json()["id"]
    assert client.put(f"/api/v1/plan-groups/{gid}", json={"name": "网络二组"}).status_code == 200
    assert client.delete(f"/api/v1/plan-groups/{gid}").status_code == 200
    assert _actions(db) == ["plan_group_create", "plan_group_update", "plan_group_delete"]


def test_report_delete_and_digest_export_are_audited(db):
    client = _client(db, "admin")
    task = InspectionTask(template_name="核心主机", scope="device", status=TaskStatus.COMPLETED)
    db.add(task)
    db.flush()
    d = DigestReport(period_type="daily", plan_id=1, biz_date=date(2026, 12, 21),
                     date_start=datetime(2026, 12, 20), date_end=datetime(2026, 12, 21),
                     report_html="<html><body><h1>日报</h1></body></html>")
    db.add(d)
    db.commit()
    assert client.delete(f"/api/v1/reports/task/{task.id}").status_code == 200
    assert client.get(f"/api/v1/digests/{d.id}/export").status_code == 200
    assert client.get(f"/api/v1/digests/{d.id}/export-pdf").status_code == 200
    actions = _actions(db)
    assert "report_delete" in actions
    assert "digest_export_html" in actions
    assert "digest_export_pdf" in actions


def test_viewer_cannot_delete_or_mutate_plan_group(db):
    client = _client(db, "viewer")
    assert client.post("/api/v1/plan-groups", json={"name": "x"}).status_code == 403
    task = InspectionTask(template_name="t", scope="device", status=TaskStatus.COMPLETED)
    db.add(task)
    db.commit()
    assert client.delete(f"/api/v1/reports/task/{task.id}").status_code == 403
    assert db.query(AuditLog).count() == 0
