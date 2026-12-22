"""任务报告明细 Excel：工作簿内容、导出接口、日报邮件附件与降级提示。"""

import asyncio
import io
import time
from datetime import datetime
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
    DigestReport, InspectionResult, InspectionTask, InspectionTemplate,
    ReportPlan, Severity, SystemSetting, TaskStatus,
)
from app.routers.auth import get_current_user
from app.schemas.auth import TokenPayload
from app.services.plan_report_service import _send_plan_email
from app.services.report_detail_export_service import (
    SHEET_ANOMALY, SHEET_COVERAGE, SHEET_DETAIL, SHEET_SCORE_DETAIL,
    SHEET_SUMMARY, SHEET_UNSCORED_DETAIL, XLSX_MEDIA_TYPE,
    build_digest_detail_workbook,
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

    Base.metadata.create_all(engine, tables=[
        InspectionTemplate.__table__, InspectionTask.__table__,
        InspectionResult.__table__, ReportPlan.__table__,
        DigestReport.__table__, SystemSetting.__table__,
    ])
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


def _result(task_id, **kw):
    base = dict(
        task_id=task_id,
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


def _seed_plan_report(db, *, period_type="daily", attach_detail_excel=True,
                      with_results=True, chain=False):
    tpl = InspectionTemplate(name="核心交易", host_group_ids=[], checks=[])
    missing_tpl = InspectionTemplate(name="未执行模板", host_group_ids=[], checks=[])
    db.add_all([tpl, missing_tpl])
    db.flush()
    task = InspectionTask(
        template_id=tpl.id if not chain else None,
        template_name="支付业务链" if chain else tpl.name,
        scope="business" if chain else "device",
        plan_id=None,
        status=TaskStatus.COMPLETED,
        trigger_type="manual",
        started_at=datetime(2026, 12, 20, 10, 0, 0),
        finished_at=datetime(2026, 12, 20, 10, 0, 5),
        total_hosts=2,
        total_checks=3,
        overall_score=80.0,
    )
    plan = ReportPlan(
        name="核心日报",
        template_ids=[] if chain else [tpl.id, missing_tpl.id],
        target_type="chain" if chain else "templates",
        periods=[{"type": "daily", "send_time": "18:30", "days": []}],
        enabled=True,
        notify_method="email",
        notify_target="ops@x.com",
        attach_detail_excel=attach_detail_excel,
    )
    db.add(plan)
    db.flush()
    task.plan_id = plan.id if chain else None
    db.add(task)
    db.flush()
    if with_results:
        result_rows = [
            _result(
                task.id, host_id=1, host_name="web-1", host_ip="10.0.0.1",
                check_name="CPU 使用率", check_type="cpu_usage",
                item_key="system.cpu.util", current_value="45",
            ),
            _result(
                task.id, host_id=2, host_name="web-2", host_ip="10.0.0.2",
                current_value="85", severity=Severity.WARNING,
                has_anomaly=True, anomaly_detail="超过告警阈值",
                checked_at=datetime(2026, 12, 20, 10, 0, 3),
            ),
            _result(
                task.id, host_id=2, host_name="web-2", host_ip="10.0.0.2",
                check_name="内存使用率", check_type="memory_usage",
                item_key="vm.memory.util", current_value="=1+1", unit="",
                severity=Severity.UNKNOWN,
            ),
        ]
        if chain:
            for item in result_rows:
                item.node_id = 99
        db.add_all(result_rows)
    if chain:
        trend = [{
            "node_id": 99, "name": "支付网关", "host_name": "web-2",
            "status": "warning", "base": "warning", "score": 80.0,
            "checks": 3, "issues": 2, "blame_path": [],
        }]
    else:
        trend = [{
            "template_id": tpl.id, "template_name": tpl.name, "task_id": task.id,
            "run_at": "12-20 10:00", "score": 80.0, "delta": None,
            "hosts": 2, "executed_hosts": 2, "expected_hosts": 2,
            "skipped_host_count": 0, "skipped_hosts": [], "issues": 2,
            "warning": 1, "error": 0, "critical": 0, "runs": 1,
            "configured_checks": 3, "total_checks": 3, "unknown": 1,
            "check_stats": [{
                "template_name": tpl.name, "check": "磁盘使用率",
                "configured": True, "total": 2, "healthy": 1, "unknown": 0,
                "warning": 1, "error": 0, "critical": 0,
                "constant_value": 80,
            }],
            "unknown_items": [{
                "host": "web-2", "check": "内存使用率", "value": "监控项不存在",
            }],
        }]
    digest = DigestReport(
        period_type=period_type,
        plan_id=plan.id,
        plan_name=plan.name,
        date_start=datetime(2026, 12, 20, 0, 0, 0),
        date_end=datetime(2026, 12, 21, 0, 0, 0),
        biz_date=datetime(2026, 12, 20).date(),
        total_reports=1,
        total_hosts=2,
        total_issues=2,
        overall_avg_score=80.0,
        trend_json=trend,
        detail_task_id=task.id if chain else None,
        status="success",
    )
    digest.report_html = "<html><body><h1>核心日报</h1></body></html>"
    db.add(digest)
    db.commit()
    db.refresh(plan)
    db.refresh(digest)
    return plan, digest, task


def _seed_smtp(db):
    for k, v in {
        "smtp_host": "smtp.test.local", "smtp_port": "587",
        "smtp_user": "u@test.local", "smtp_password": "pw",
        "smtp_from": "patrol@test.local",
    }.items():
        db.add(SystemSetting(key=k, value=v))
    db.commit()


class _FakeSMTP:
    instances = []

    def __init__(self, *a, **k):
        self.sent = []
        _FakeSMTP.instances.append(self)

    def starttls(self, context=None):
        pass

    def login(self, user, password):
        pass

    def sendmail(self, frm, to_list, msg):
        self.sent.append((frm, to_list, msg))
        return {}

    def quit(self):
        pass

    @classmethod
    def reset(cls):
        cls.instances = []


def _install_smtp(db, monkeypatch):
    from app.services import mailer
    monkeypatch.setattr(mailer.smtplib, "SMTP_SSL", _FakeSMTP)
    monkeypatch.setattr(mailer.smtplib, "SMTP", _FakeSMTP)
    _seed_smtp(db)
    _FakeSMTP.reset()


def _parse_sent(raw):
    from email import policy
    from email.parser import BytesParser
    msg = BytesParser(policy=policy.default).parsebytes(raw.encode("utf-8"))
    body_part = msg.get_body(preferencelist=("html", "plain"))
    body = body_part.get_content() if body_part is not None else ""
    attachments = list(msg.iter_attachments())
    return msg, body, attachments


def test_detail_workbook_sheets_rows_coverage_and_sanitization(db):
    _plan, digest, _task = _seed_plan_report(db)

    content = build_digest_detail_workbook(db, digest)
    wb = load_workbook(io.BytesIO(content))
    assert wb.sheetnames == [SHEET_SUMMARY, SHEET_DETAIL, SHEET_ANOMALY, SHEET_COVERAGE]

    summary = wb[SHEET_SUMMARY]
    summary_values = [str(c.value) for row in summary.iter_rows() for c in row if c.value]
    assert "核心日报" in summary_values
    assert "未执行模板" in summary_values
    assert any("疑似恒定值 80" in v for v in summary_values)

    detail = wb[SHEET_DETAIL]
    headers = [c.value for c in detail[1]]
    assert headers == [
        "设备名称", "IP", "CPU 使用率", "磁盘使用率", "内存使用率",
    ]
    rows = [
        [c.value for c in row]
        for row in detail.iter_rows(min_row=2)
    ]
    assert len(rows) == 2
    by_host = {r[0]: r for r in rows}
    assert by_host["web-1"][1] == "10.0.0.1"
    assert by_host["web-1"][2] == "45%"
    assert by_host["web-1"][3] == "—"
    assert by_host["web-1"][4] == "—"
    assert by_host["web-2"][1] == "10.0.0.2"
    assert by_host["web-2"][2] == "—"
    assert by_host["web-2"][3] == "85%"
    assert by_host["web-2"][4] == "'=1+1"  # 公式注入文本被转义
    assert detail.freeze_panes == "A2"

    anomaly = wb[SHEET_ANOMALY]
    assert [c.value for c in anomaly[1]] == [
        "设备名称", "IP", "磁盘使用率", "内存使用率",
    ]
    anomaly_rows = [[c.value for c in row] for row in anomaly.iter_rows(min_row=2)]
    assert len(anomaly_rows) == 1
    assert anomaly_rows[0][:4] == ["web-2", "10.0.0.2", "85%", "'=1+1"]
    assert "告警阈值: > 80" in anomaly["C2"].comment.text
    assert "超过告警阈值" in anomaly["C2"].comment.text
    assert "未知" in anomaly["D2"].comment.text
    assert anomaly["C2"].fill.fgColor.rgb.endswith("FDF6DD")
    assert anomaly["D2"].fill.fgColor.rgb.endswith("F4F4F4")
    assert anomaly.freeze_panes == "A2"
    assert anomaly.auto_filter.ref == "A1:D2"

    coverage = wb[SHEET_COVERAGE]
    coverage_values = [str(c.value) for row in coverage.iter_rows() for c in row if c.value]
    assert "未执行模板" in coverage_values
    assert "监控项不存在" in coverage_values
    assert any("疑似数据质量：2 台均为 80" in v for v in coverage_values)


def test_detail_workbook_chain_uses_persisted_task(db):
    _plan, digest, _task = _seed_plan_report(db, chain=True)
    digest.trend_json = [
        *digest.trend_json,
        {"node_id": 100, "name": "数据库", "host_name": "web-1",
         "status": "healthy", "base": "healthy", "score": 100.0,
         "checks": 0, "issues": 0, "blame_path": []},
    ]
    db.commit()

    wb = load_workbook(io.BytesIO(build_digest_detail_workbook(db, digest)))
    summary = wb[SHEET_SUMMARY]
    summary_rows = {
        str(row[0].value): row[1].value
        for row in summary.iter_rows() if len(row) > 1 and row[0].value
    }
    assert summary_rows["节点数"] == 2
    assert summary_rows["评分节点"] == "2 / 2"
    assert summary_rows["评分节点结果条数"] == 3
    assert wb.sheetnames == [
        SHEET_SUMMARY, SHEET_SCORE_DETAIL, SHEET_ANOMALY, SHEET_COVERAGE,
    ]
    detail = wb[SHEET_SCORE_DETAIL]
    assert [c.value for c in detail[1]] == [
        "设备名称", "IP", "CPU 使用率", "磁盘使用率", "内存使用率",
    ]
    rows = [[c.value for c in row] for row in detail.iter_rows(min_row=2)]
    assert len(rows) == 2
    assert {r[0] for r in rows} == {"web-1", "web-2"}


def test_chain_workbook_splits_scored_and_unscored_nodes(db):
    _plan, digest, task = _seed_plan_report(db, chain=True)
    digest.trend_json = [
        {
            "node_id": 99, "name": "支付网关", "host_name": "web-2",
            "target_type": "host", "status": "warning", "base": "warning",
            "score": 80.0, "score_enabled": True, "propagate_enabled": True,
            "weight": 1.0, "checks": 3, "issues": 2, "score_checks": 2,
            "blame_path": [],
        },
        {
            "node_id": 100, "name": "VDI 桌面", "host_group_name": "VDI",
            "target_type": "host_group", "status": "healthy", "base": "healthy",
            "score": 100.0, "score_enabled": False, "propagate_enabled": True,
            "weight": 0.0, "checks": 1, "issues": 0, "score_checks": 0,
            "host_count": 1, "blame_path": [],
        },
    ]
    db.add(_result(
        task.id, node_id=100, host_id=3, host_name="vdi-01", host_ip="10.0.0.3",
        check_name="CPU 使用率", check_type="cpu_usage",
        item_key="system.cpu.util", current_value="无数据",
        severity=Severity.UNKNOWN,
    ))
    db.commit()

    wb = load_workbook(io.BytesIO(build_digest_detail_workbook(db, digest)))
    assert wb.sheetnames == [
        SHEET_SUMMARY, SHEET_SCORE_DETAIL, SHEET_UNSCORED_DETAIL,
        SHEET_ANOMALY, SHEET_COVERAGE,
    ]
    summary = wb[SHEET_SUMMARY]
    summary_rows = {
        str(row[0].value): row[1].value
        for row in summary.iter_rows() if len(row) > 1 and row[0].value
    }
    assert summary_rows["评分节点"] == "1 / 2"
    assert summary_rows["评分主机"] == 2
    assert summary_rows["评分检查项"] == 2
    assert summary_rows["评分节点结果条数"] == 3

    scored = wb[SHEET_SCORE_DETAIL]
    scored_hosts = {row[0].value for row in scored.iter_rows(min_row=2)}
    assert scored_hosts == {"web-1", "web-2"}

    unscored = wb[SHEET_UNSCORED_DETAIL]
    assert [c.value for c in unscored[1]] == ["设备名称", "IP", "CPU 使用率"]
    assert [c.value for c in unscored[2]][:3] == ["vdi-01", "10.0.0.3", "无数据%"]

    anomaly = wb[SHEET_ANOMALY]
    anomaly_hosts = {row[0].value for row in anomaly.iter_rows(min_row=2)}
    assert anomaly_hosts == {"web-2"}
    assert [c.value for c in anomaly[1]] == [
        "设备名称", "IP", "磁盘使用率", "内存使用率",
    ]

    coverage = wb[SHEET_COVERAGE]
    coverage_values = [
        str(c.value) for row in coverage.iter_rows() for c in row if c.value
    ]
    assert "参与评分" in coverage_values
    assert any("非评分节点另有 1 项未知结果" in v for v in coverage_values)


def test_detail_matrix_groups_instances_and_aggregates_duplicates(db):
    _plan, digest, task = _seed_plan_report(db, with_results=False)
    db.add_all([
        _result(
            task.id, host_id=1, host_name="web-1",
            check_name="磁盘使用率", instance="/", current_value="10",
            severity=Severity.HEALTHY,
        ),
        _result(
            task.id, host_id=1, host_name="web-1",
            check_name="磁盘使用率", instance="/", current_value="20",
            severity=Severity.UNKNOWN,
        ),
        _result(
            task.id, host_id=1, host_name="web-1",
            check_name="磁盘使用率", instance="/data", current_value="90",
            severity=Severity.WARNING, has_anomaly=True,
            anomaly_detail="空间不足",
        ),
    ])
    db.commit()

    wb = load_workbook(io.BytesIO(build_digest_detail_workbook(db, digest)))
    detail = wb[SHEET_DETAIL]
    assert [c.value for c in detail[1]] == [
        "设备名称", "IP", "磁盘使用率 · /", "磁盘使用率 · /data",
    ]
    assert [c.value for c in detail[2]][:4] == [
        "web-1", "10.0.0.1", "10%\n20%", "90%",
    ]
    assert detail["C2"].fill.fgColor.rgb.endswith("F4F4F4")
    assert detail["C2"].comment is not None
    assert detail["D2"].comment is not None


def test_export_detail_api_success_and_404s(client, db):
    _plan, digest, _task = _seed_plan_report(db)

    resp = client.get(f"/api/v1/digests/{digest.id}/export-detail")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith(XLSX_MEDIA_TYPE)
    cd = resp.headers["content-disposition"]
    filename = unquote(cd.split("filename*=utf-8''", 1)[1])
    assert filename == "核心日报_日报明细_20261220.xlsx"
    wb = load_workbook(io.BytesIO(resp.content))
    assert wb.sheetnames == [SHEET_SUMMARY, SHEET_DETAIL, SHEET_ANOMALY, SHEET_COVERAGE]

    assert client.get("/api/v1/digests/99999/export-detail").status_code == 404

    global_report = DigestReport(
        period_type="weekly", plan_id=0,
        date_start=datetime(2026, 12, 14), date_end=datetime(2026, 12, 20),
        biz_date=datetime(2026, 12, 14).date(), trend_json=[], status="success",
    )
    db.add(global_report)
    db.commit()
    assert client.get(f"/api/v1/digests/{global_report.id}/export-detail").status_code == 404

    _p2, empty_digest, _t2 = _seed_plan_report(db, with_results=False)
    resp404 = client.get(f"/api/v1/digests/{empty_digest.id}/export-detail")
    assert resp404.status_code == 404
    assert "没有对应的巡检明细数据" in resp404.json()["detail"]


def test_daily_email_attaches_excel(db, monkeypatch):
    _install_smtp(db, monkeypatch)
    plan, digest, _task = _seed_plan_report(db, period_type="daily")

    assert asyncio.run(_send_plan_email(db, plan, digest, "日报")) is True
    _frm, _to, raw = _FakeSMTP.instances[0].sent[0]
    msg, body, attachments = _parse_sent(raw)
    assert msg.get_content_type() == "multipart/mixed"
    assert "（2026-12-20）" in str(msg.get("Subject", ""))
    assert "核心日报" in body and "明细 Excel 未附带" not in body
    assert len(attachments) == 1
    att = attachments[0]
    assert att.get_content_type() == XLSX_MEDIA_TYPE
    assert att.get_filename() == "核心日报_日报明细_20261220.xlsx"
    payload = att.get_payload(decode=True)
    assert payload[:2] == b"PK"
    assert load_workbook(io.BytesIO(payload)).sheetnames == [
        SHEET_SUMMARY, SHEET_DETAIL, SHEET_ANOMALY, SHEET_COVERAGE,
    ]


def test_weekly_or_disabled_plan_has_no_attachment(db, monkeypatch):
    _install_smtp(db, monkeypatch)
    plan_w, digest_w, _task = _seed_plan_report(db, period_type="weekly")
    assert asyncio.run(_send_plan_email(db, plan_w, digest_w, "周报")) is True
    msg, _body, attachments = _parse_sent(_FakeSMTP.instances[0].sent[0][2])
    assert msg.get_content_type() == "multipart/alternative"
    assert attachments == []

    _FakeSMTP.reset()
    plan_d, digest_d, _task2 = _seed_plan_report(
        db, period_type="daily", attach_detail_excel=False)
    assert asyncio.run(_send_plan_email(db, plan_d, digest_d, "日报")) is True
    msg2, _body2, attachments2 = _parse_sent(_FakeSMTP.instances[0].sent[0][2])
    assert msg2.get_content_type() == "multipart/alternative"
    assert attachments2 == []


def test_export_html_filename_uses_report_day(client, db):
    _plan, digest, _task = _seed_plan_report(db, period_type="daily")
    resp = client.get(f"/api/v1/digests/{digest.id}/export")
    assert resp.status_code == 200
    filename = unquote(resp.headers["content-disposition"].split("filename*=utf-8''", 1)[1])
    assert filename == "综合巡检日报_20261220.html"


def test_attachment_failure_and_oversize_send_summary_with_notice(db, monkeypatch):
    _install_smtp(db, monkeypatch)
    from app.services import report_detail_export_service as export_mod
    plan, digest, _task = _seed_plan_report(db, period_type="daily")

    def _boom(*a, **k):
        raise RuntimeError("writer exploded")

    monkeypatch.setattr(export_mod, "build_digest_detail_workbook", _boom)
    assert asyncio.run(_send_plan_email(db, plan, digest, "日报")) is True
    msg, body, attachments = _parse_sent(_FakeSMTP.instances[0].sent[0][2])
    assert msg.get_content_type() == "multipart/alternative"
    assert attachments == []
    assert "明细 Excel 未附带：生成失败" in body

    _FakeSMTP.reset()
    from app.services import plan_report_service as prs
    monkeypatch.setattr(export_mod, "build_digest_detail_workbook", lambda *a, **k: b"12345")
    monkeypatch.setattr(prs, "MAX_DETAIL_ATTACHMENT_BYTES", 4)
    assert asyncio.run(_send_plan_email(db, plan, digest, "日报")) is True
    msg2, body2, attachments2 = _parse_sent(_FakeSMTP.instances[0].sent[0][2])
    assert attachments2 == []
    assert "超过邮件附件上限" in body2


def test_daily_email_without_result_data_reports_missing_detail(db, monkeypatch):
    _install_smtp(db, monkeypatch)
    plan, digest, _task = _seed_plan_report(db, period_type="daily", with_results=False)

    assert asyncio.run(_send_plan_email(db, plan, digest, "日报")) is True
    msg, body, attachments = _parse_sent(_FakeSMTP.instances[0].sent[0][2])
    assert msg.get_content_type() == "multipart/alternative"
    assert attachments == []
    assert "明细 Excel 未附带：该报告没有可导出的巡检结果数据" in body
