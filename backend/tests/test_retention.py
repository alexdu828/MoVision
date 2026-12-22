"""P1：业务数据 90 天保留期清理测试。"""
from datetime import datetime, timedelta

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models.models import (
    CollectionRun, DigestReport, InspectionResult, InspectionTask, TrendRisk, TaskStatus,
)
from app.services.retention_service import cleanup_expired_data


def _session():
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def _attach(conn, _):
        cur = conn.cursor()
        cur.execute("ATTACH DATABASE ':memory:' AS public")
        cur.close()

    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def test_cleanup_expired_data_removes_old_rows_and_keeps_recent():
    db = _session()
    try:
        old = datetime.now() - timedelta(days=100)
        new = datetime.now() - timedelta(days=10)
        old_task = InspectionTask(template_name="old", scope="device", status=TaskStatus.COMPLETED,
                                  created_at=old, started_at=old, finished_at=old)
        new_task = InspectionTask(template_name="new", scope="device", status=TaskStatus.COMPLETED,
                                  created_at=new, started_at=new, finished_at=new)
        db.add_all([old_task, new_task])
        db.flush()
        db.add_all([
            InspectionResult(task_id=old_task.id, host_id=1, host_name="h", check_type="cpu_usage",
                             check_name="CPU", checked_at=old),
            InspectionResult(task_id=new_task.id, host_id=1, host_name="h", check_type="cpu_usage",
                             check_name="CPU", checked_at=new),
            TrendRisk(task_id=old_task.id, host_name="h", created_at=old, detected_at=old),
            TrendRisk(task_id=new_task.id, host_name="h", created_at=new, detected_at=new),
            DigestReport(period_type="daily", plan_id=1, biz_date=old.date(),
                         date_start=old, date_end=old, created_at=old),
            DigestReport(period_type="daily", plan_id=1, biz_date=new.date(),
                         date_start=new, date_end=new, created_at=new),
            CollectionRun(trigger_type="scheduled", mode="incremental", status="success",
                          started_at=old, task_ids=[]),
            CollectionRun(trigger_type="scheduled", mode="incremental", status="success",
                          started_at=new, task_ids=[]),
        ])
        db.commit()
        counts = cleanup_expired_data(db, days=90)
        assert counts == {"trend_risks": 1, "results": 1, "tasks": 1,
                          "digests": 1, "collection_runs": 1}
        assert [t.template_name for t in db.query(InspectionTask).all()] == ["new"]
        assert db.query(InspectionResult).count() == 1
        assert db.query(TrendRisk).count() == 1
        assert db.query(DigestReport).count() == 1
        assert db.query(CollectionRun).count() == 1
    finally:
        db.close()
