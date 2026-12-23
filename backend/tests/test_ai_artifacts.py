"""阶段三 Artifact 最小闭环：渲染、安全消毒、持久化、权限、限制、过期与追问生成。"""

import asyncio
import io
import json
from datetime import datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.database import Base
from app.models.models import AIArtifact
from app.routers.reports import ai as reports_router
from app.routers.reports import artifacts as artifacts_router
from app.services.ai import followup
from app.services.ai import artifact_renderer
from app.services.ai.artifact_renderer import (
    TRUNCATED_WARNING,
    build_analysis_result,
    build_xlsx_preview_document,
    detect_artifact_request,
    render_artifact,
    sanitize_html_fragment,
)
from app.services.ai.artifact_types import (
    ArtifactExpiredError,
    ArtifactLimitError,
    ArtifactNotFoundError,
    ArtifactPathError,
    ArtifactSizeError,
    ArtifactSpec,
)
from app.services.ai.artifacts import (
    build_preview_html,
    cleanup_expired_artifacts,
    create_artifacts_for_analysis,
    get_owned_artifact,
    list_owned_artifacts,
    resolve_storage_path,
)


class User:
    def __init__(self, sub):
        self.sub = sub


CFG = {
    "api_url": "http://ai.test/v1",
    "api_key": "test-key",
    "model": "test-model",
    "timeout": 30,
    "max_tokens": 600,
    "temperature": 0.2,
}


def _session():
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def _attach(conn, _):
        cur = conn.cursor()
        cur.execute("ATTACH DATABASE ':memory:' AS public")
        cur.close()

    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


@pytest.fixture(autouse=True)
def _isolate_artifacts(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "ARTIFACT_DIR", str(tmp_path / "ai-artifacts"))
    monkeypatch.setattr(settings, "ARTIFACT_TTL_HOURS", 168)
    monkeypatch.setattr(settings, "ARTIFACT_MAX_BYTES", 2 * 1024 * 1024)
    monkeypatch.setattr(settings, "ARTIFACT_MAX_PER_USER", 200)
    monkeypatch.setattr(settings, "ARTIFACT_MAX_PER_TURN", 4)
    followup.clear_followup_sessions()
    yield
    followup.clear_followup_sessions()


def _analysis(**kwargs):
    defaults = dict(
        analysis_id="analysis-1",
        markdown_report="## 一、故障概览\n\n核心数据库容量风险。\n\n## 二、故障链分析\n\n1. 磁盘满 → 写入失败。",
        summary="核心数据库容量风险。",
        scope="已选问题 1 条",
        risk_level="high",
        stats={"total": 1, "by_level": {"crit": 1}, "by_source": {"zabbix": 1}},
    )
    defaults.update(kwargs)
    return build_analysis_result(**defaults)


def _spec(fmt="md", **kwargs):
    return ArtifactSpec(format=fmt, source_ref="summary_report", **kwargs)


def test_markdown_and_html_rendering_are_deterministic_and_safe(tmp_path):
    result = _analysis()
    md = render_artifact(result, _spec("md"))
    html = render_artifact(result, _spec("html"))

    assert md.format == "md" and md.extension == "md"
    assert md.content.decode("utf-8").startswith("# 深度根因分析报告")
    assert "核心数据库容量风险" in md.content.decode("utf-8")
    assert html.format == "html" and html.extension == "html"
    text = html.content.decode("utf-8")
    assert "<!doctype html>" in text
    assert "<h3>一、故障概览</h3>" in text
    assert "<script" not in text.lower()
    assert "http://" not in text and "https://" not in text
    assert md.preview_body_html == html.preview_body_html


def test_html_sanitizer_drops_dangerous_markup_and_attributes():
    raw = (
        '<h2 onclick="evil()">标题</h2>'
        '<script>alert(1)</script>'
        '<style>body{display:none}</style>'
        '<iframe src="https://evil.test"></iframe>'
        '<img src=x onerror="alert(1)">'
        '<a href="javascript:alert(1)">链接</a>'
        '<div style="color:red" class="md-table-wrap arbitrary" data-x="1">内容</div>'
        '<table class="ai-table"><tr><td class="md-align-right x">右</td></tr></table>'
    )
    clean = sanitize_html_fragment(raw)
    lower = clean.lower()
    for needle in ("<script", "</script", "<style", "<iframe", "<img", "onclick", "onerror",
                   "javascript:", "style=", "data-x", "arbitrary"):
        assert needle not in lower
    assert "标题" in clean and "链接" in clean and "内容" in clean
    assert 'class="md-table-wrap"' in clean
    assert 'class="ai-table"' in clean
    assert 'class="md-align-right"' in clean
    # 未闭合/恶意标签不会破坏最终文档结构
    doc = build_preview_html(
        AIArtifact(title="标题", preview_json={"body_html": "<p onclick=x>正文</p><script>x</script>"})
    )
    assert "<p>正文</p>" in doc and "<script" not in doc.lower() and "onclick" not in doc


def test_truncated_analysis_adds_warning_to_file_and_preview():
    result = _analysis(truncated=True, finish_reason="length")
    rendered = render_artifact(result, _spec("md"))
    text = rendered.content.decode("utf-8")
    assert TRUNCATED_WARNING in rendered.warnings
    assert TRUNCATED_WARNING in text
    assert "> **注意**" in text


def test_create_persists_files_and_enforces_owner_isolation():
    db = _session()
    try:
        refs = create_artifacts_for_analysis(
            db, "alice", _analysis(), [_spec("md"), _spec("html")], conversation_id="conv-1"
        )
        assert len(refs) == 2
        assert {r.format for r in refs} == {"md", "html"}
        assert all(r.id and r.status == "ready" and r.download_url.endswith("/download") for r in refs)
        assert all("storage_path" not in r.to_dict() for r in refs)

        for ref in refs:
            row = db.query(AIArtifact).filter(AIArtifact.id == ref.id).one()
            path = resolve_storage_path(row.storage_path)
            assert path.exists() and path.is_file()
            assert path.parent.name == row.created_at.strftime("%Y%m%d")

        alice_items = list_owned_artifacts(db, "alice", analysis_id="analysis-1")
        assert {i.id for i in alice_items} == {r.id for r in refs}
        assert list_owned_artifacts(db, "bob", analysis_id="analysis-1") == []
        assert list_owned_artifacts(db, "alice", conversation_id="conv-1")
        assert list_owned_artifacts(db, "bob", conversation_id="conv-1") == []

        row, path = get_owned_artifact(db, "alice", refs[0].id)
        assert row.owner == "alice" and path.exists()
        with pytest.raises(ArtifactNotFoundError):
            get_owned_artifact(db, "bob", refs[0].id)
    finally:
        db.close()


def test_router_rejects_cross_user_and_traversal_paths():
    db = _session()
    try:
        refs = create_artifacts_for_analysis(db, "alice", _analysis(), [_spec("html")])
        artifact_id = refs[0].id

        listed = artifacts_router.list_artifacts(
            analysis_id="", conversation_id="", db=db, user=User("alice"), limit=20
        )
        assert listed["total"] == 1 and listed["items"][0]["id"] == artifact_id
        assert artifacts_router.list_artifacts(
            analysis_id="", conversation_id="", db=db, user=User("bob"), limit=20
        )["total"] == 0

        with pytest.raises(HTTPException) as exc:
            artifacts_router.preview_artifact(artifact_id, db=db, user=User("bob"))
        assert exc.value.status_code == 404
        with pytest.raises(HTTPException) as exc:
            artifacts_router.download_artifact(artifact_id, db=db, user=User("bob"))
        assert exc.value.status_code == 404

        preview = artifacts_router.preview_artifact(artifact_id, db=db, user=User("alice"))
        assert preview["artifact"]["id"] == artifact_id
        assert "<!doctype html>" in preview["html"] and "<script" not in preview["html"].lower()
        download = artifacts_router.download_artifact(artifact_id, db=db, user=User("alice"))
        assert download.path == str(resolve_storage_path(
            db.query(AIArtifact).filter(AIArtifact.id == artifact_id).one().storage_path
        ))

        # 篡改数据库路径后，下载/预览必须拒绝，不能读取根目录外文件
        row = db.query(AIArtifact).filter(AIArtifact.id == artifact_id).one()
        row.storage_path = "../../etc/passwd"
        db.commit()
        with pytest.raises(HTTPException) as exc:
            artifacts_router.download_artifact(artifact_id, db=db, user=User("alice"))
        assert exc.value.status_code == 404
        with pytest.raises(HTTPException) as exc:
            artifacts_router.preview_artifact(artifact_id, db=db, user=User("alice"))
        assert exc.value.status_code == 404
    finally:
        db.close()


def test_resolve_storage_path_rejects_absolute_traversal_and_symlink(tmp_path):
    with pytest.raises(ArtifactPathError):
        resolve_storage_path("../escape.md")
    with pytest.raises(ArtifactPathError):
        resolve_storage_path("/etc/passwd")
    with pytest.raises(ArtifactPathError):
        resolve_storage_path("")

    root = tmp_path / "ai-artifacts"
    root.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    link = root / "link"
    link.symlink_to(outside, target_is_directory=True)
    with pytest.raises(ArtifactPathError):
        resolve_storage_path("link/secret.txt")


def test_size_per_turn_and_per_user_limits_roll_back_batch(monkeypatch):
    db = _session()
    try:
        monkeypatch.setattr(settings, "ARTIFACT_MAX_BYTES", 16)
        with pytest.raises(ArtifactSizeError):
            create_artifacts_for_analysis(db, "alice", _analysis(), [_spec("md")])
        assert db.query(AIArtifact).count() == 0

        monkeypatch.setattr(settings, "ARTIFACT_MAX_BYTES", 2 * 1024 * 1024)
        monkeypatch.setattr(settings, "ARTIFACT_MAX_PER_TURN", 1)
        with pytest.raises(ArtifactLimitError):
            create_artifacts_for_analysis(db, "alice", _analysis(), [_spec("md"), _spec("html")])
        assert db.query(AIArtifact).count() == 0

        monkeypatch.setattr(settings, "ARTIFACT_MAX_PER_TURN", 4)
        monkeypatch.setattr(settings, "ARTIFACT_MAX_PER_USER", 1)
        create_artifacts_for_analysis(db, "alice", _analysis(), [_spec("md")])
        with pytest.raises(ArtifactLimitError):
            create_artifacts_for_analysis(db, "alice", _analysis(), [_spec("md")])
        assert db.query(AIArtifact).count() == 1
    finally:
        db.close()


def test_expired_artifact_returns_410_and_cleanup_removes_file():
    db = _session()
    try:
        refs = create_artifacts_for_analysis(db, "alice", _analysis(), [_spec("md"), _spec("html")])
        rows = db.query(AIArtifact).order_by(AIArtifact.id).all()
        old_row = rows[0]
        old_path = resolve_storage_path(old_row.storage_path)
        old_row.expires_at = datetime.now() - timedelta(hours=1)
        db.commit()

        with pytest.raises(ArtifactExpiredError):
            get_owned_artifact(db, "alice", old_row.id)
        assert not old_path.exists()
        db.refresh(old_row)
        assert old_row.status == "expired"

        # 再过期一个，验证批量清理与剩余文件保留
        other_row = rows[1]
        other_path = resolve_storage_path(other_row.storage_path)
        other_row.expires_at = datetime.now() - timedelta(hours=1)
        db.commit()
        result = cleanup_expired_artifacts(db, owner="alice")
        assert result == {"expired": 1, "files_removed": 1}
        assert not other_path.exists()
        assert list_owned_artifacts(db, "alice") == []

        # 路由层过期返回 410
        with pytest.raises(HTTPException) as exc:
            artifacts_router.download_artifact(refs[0].id, db=db, user=User("alice"))
        assert exc.value.status_code == 410
    finally:
        db.close()


def test_pdf_and_docx_rendering_and_preview_mode(monkeypatch):
    captured = {}

    def fake_pdf(html_document: str) -> bytes:
        captured["html"] = html_document
        return b"%PDF-1.4\nfake"

    monkeypatch.setattr(artifact_renderer, "_render_pdf_bytes", fake_pdf)
    result = _analysis(
        truncated=True,
        markdown_report=(
            "## 一、故障概览\n\n核心数据库容量风险。\n\n"
            "| 指标 | 值 |\n| --- | --- |\n| 磁盘 | 95% |\n\n"
            "- 项目一\n- 项目二"
        ),
    )
    pdf = render_artifact(result, _spec("pdf"))
    assert pdf.content.startswith(b"%PDF-")
    assert "核心数据库容量风险" in captured["html"]
    assert pdf.kind == "document" and pdf.extension == "pdf"
    assert pdf.mime == "application/pdf"
    assert pdf.preview_json == {"download_only": True, "format": "pdf"}
    assert TRUNCATED_WARNING in pdf.warnings

    docx = render_artifact(result, _spec("docx"))
    assert docx.content.startswith(b"PK")
    assert docx.kind == "document" and docx.extension == "docx"
    assert "wordprocessingml.document" in docx.mime
    assert docx.preview_json == {"download_only": True, "format": "docx"}
    assert TRUNCATED_WARNING in docx.warnings
    from docx import Document

    doc = Document(io.BytesIO(docx.content))
    assert any("核心数据库容量风险" in p.text for p in doc.paragraphs)
    assert any(p.style.name.startswith("Heading") for p in doc.paragraphs)
    assert doc.tables


def test_xlsx_multi_sheet_formula_injection_limit_and_preview(monkeypatch):
    monkeypatch.setattr(settings, "ARTIFACT_MAX_XLSX_ROWS", 2)
    problems = [
        {
            "source": "zabbix", "title": "=HYPERLINK(\"http://evil\",\"x\")",
            "level": "crit", "level_label": "严重", "hosts": "host-1",
            "value": "95%", "context": "核心业务", "time": "2026-12-23 10:00",
        },
        {
            "source": "patrol", "title": "+1+1", "level": "warn",
            "level_label": "警告", "hosts": "host-2", "value": "80%",
            "context": "磁盘", "time": "2026-12-23 10:01",
        },
        {
            "source": "zabbix", "title": "-2-2", "level": "info",
            "level_label": "信息", "hosts": "host-3", "value": "1",
            "context": "信息", "time": "2026-12-23 10:02",
        },
    ]
    result = _analysis(problems=problems, truncated=True)
    spec = ArtifactSpec(
        kind="spreadsheet", format="xlsx", source_ref="selected_problems",
        dataset_ref="selected_problems",
    )
    rendered = render_artifact(result, spec)
    assert rendered.kind == "spreadsheet" and rendered.extension == "xlsx"
    assert TRUNCATED_WARNING in rendered.warnings
    assert any("超过 2 行" in warning for warning in rendered.warnings)
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(rendered.content))
    assert wb.sheetnames == ["统计概览", "问题清单", "报告摘要"]
    ws = wb["问题清单"]
    assert ws.max_row == 3
    assert ws["D2"].value == "'=HYPERLINK(\"http://evil\",\"x\")"
    assert ws["D2"].data_type == "s"
    assert ws["D3"].value == "'+1+1"
    assert ws["D3"].data_type == "s"
    assert "=HYPERLINK" not in str(wb["统计概览"]["B2"].value)

    sheets = rendered.preview_json["sheets"]
    assert [sheet["name"] for sheet in sheets] == ["统计概览", "问题清单", "报告摘要"]
    assert len(sheets[1]["rows"]) == 3
    html = build_xlsx_preview_document("问题清单", rendered.preview_json)
    assert "问题清单" in html and "HYPERLINK" in html
    assert "<script" not in html.lower()


def test_xlsx_requires_structured_problems():
    spec = ArtifactSpec(
        kind="spreadsheet", format="xlsx", source_ref="selected_problems",
        dataset_ref="selected_problems",
    )
    with pytest.raises(ArtifactLimitError, match="缺少结构化问题清单"):
        render_artifact(_analysis(), spec)


def test_router_preview_modes_for_pdf_docx_xlsx(monkeypatch):
    monkeypatch.setattr(artifact_renderer, "_render_pdf_bytes", lambda _: b"%PDF-1.4\nfake")
    db = _session()
    try:
        result = _analysis(problems=[{
            "source": "zabbix", "title": "磁盘空间不足", "level": "crit",
            "level_label": "严重", "hosts": "host-1", "value": "95%",
            "context": "核心业务", "time": "2026-12-23 10:00",
        }])
        refs = create_artifacts_for_analysis(db, "alice", result, [
            ArtifactSpec(format="pdf", source_ref="summary_report"),
            ArtifactSpec(format="docx", source_ref="summary_report"),
            ArtifactSpec(
                kind="spreadsheet", format="xlsx", source_ref="selected_problems",
                dataset_ref="selected_problems",
            ),
        ])
        by_fmt = {ref.format: ref for ref in refs}
        assert by_fmt["pdf"].preview["type"] == "download_only"
        assert by_fmt["docx"].preview["type"] == "download_only"
        assert by_fmt["xlsx"].preview["type"] == "table"
        assert by_fmt["xlsx"].kind == "spreadsheet"

        pdf_preview = artifacts_router.preview_artifact(
            by_fmt["pdf"].id, db=db, user=User("alice")
        )
        assert pdf_preview["preview_type"] == "download_only"
        assert "下载" in pdf_preview["html"]
        assert "<script" not in pdf_preview["html"].lower()
        xlsx_preview = artifacts_router.preview_artifact(
            by_fmt["xlsx"].id, db=db, user=User("alice")
        )
        assert xlsx_preview["preview_type"] == "table"
        assert "统计概览" in xlsx_preview["html"]
        assert xlsx_preview["preview"]["sheets"]

        with pytest.raises(HTTPException) as exc:
            artifacts_router.preview_artifact(by_fmt["pdf"].id, db=db, user=User("bob"))
        assert exc.value.status_code == 404
        with pytest.raises(HTTPException) as exc:
            artifacts_router.download_artifact(by_fmt["xlsx"].id, db=db, user=User("bob"))
        assert exc.value.status_code == 404
    finally:
        db.close()


def test_detect_artifact_request_cases():
    assert detect_artifact_request("请生成 Markdown 文件") == ["md"]
    assert detect_artifact_request("导出 HTML 报告") == ["html"]
    assert detect_artifact_request("把结果转成 md 和 html") == ["md", "html"]
    assert detect_artifact_request("请生成 PDF 文件") == ["pdf"]
    assert detect_artifact_request("导出 Word 文档") == ["docx"]
    assert detect_artifact_request("导出 Excel 问题清单") == ["xlsx"]
    assert detect_artifact_request("把结果转成 PDF 和 Word") == ["pdf", "docx"]
    assert detect_artifact_request("生成 PDF、Word、Excel") == ["pdf", "docx", "xlsx"]
    assert detect_artifact_request("如何生成 HTML 文件？") == []
    assert detect_artifact_request("不要生成文件，只解释原因") == []
    assert detect_artifact_request("请根据截图判断根因") == []


def _patch_summary_generator(monkeypatch):
    class FakeGenerator:
        def __init__(self, *args, **kwargs):
            pass

        async def generate(self, problems, stats):
            return {
                "summary": "多个核心问题指向资源瓶颈。",
                "risk_level": "high",
                "report_markdown": "## 一、故障概览\n\n资源瓶颈。\n\n## 二、故障链分析\n\n1. 容量不足。",
            }

    monkeypatch.setattr(reports_router, "_load_ai_config", lambda db: CFG)
    monkeypatch.setattr(reports_router, "OverallSummaryGenerator", FakeGenerator)


def _summary_req():
    return reports_router.ProblemSummaryReq(
        scope="已选问题 1 条",
        problems=[reports_router.ProblemSummaryItem(
            source="zabbix", title="磁盘空间不足", level="crit", level_label="严重",
            hosts="host-1", value="95%", context="核心业务", time="2026-12-23 10:00",
        )],
    )


def test_initial_summary_persists_artifacts_for_current_user(monkeypatch):
    _patch_summary_generator(monkeypatch)
    db = _session()
    try:
        res = asyncio.run(reports_router.summarize_problems(_summary_req(), db=db, user=User("alice")))
        assert res["analysis_id"]
        assert len(res["artifacts"]) == 2
        assert res["artifact_warnings"] == []
        assert all(a["analysis_id"] == res["analysis_id"] for a in res["artifacts"])
        assert list_owned_artifacts(db, "alice", analysis_id=res["analysis_id"])
        assert list_owned_artifacts(db, "bob", analysis_id=res["analysis_id"]) == []
    finally:
        db.close()


def test_initial_summary_honors_explicit_formats(monkeypatch):
    _patch_summary_generator(monkeypatch)
    db = _session()
    try:
        req = _summary_req()
        req.formats = ["docx", "xlsx"]
        res = asyncio.run(reports_router.summarize_problems(req, db=db, user=User("alice")))
        assert {a["format"] for a in res["artifacts"]} == {"docx", "xlsx"}
        by_fmt = {a["format"]: a for a in res["artifacts"]}
        assert by_fmt["docx"]["kind"] == "document"
        assert by_fmt["xlsx"]["kind"] == "spreadsheet"
        assert by_fmt["xlsx"]["preview"]["type"] == "table"
        assert res["artifact_warnings"] == []
    finally:
        db.close()


def test_initial_summary_artifact_failure_does_not_block_report(monkeypatch):
    _patch_summary_generator(monkeypatch)
    monkeypatch.setattr(reports_router, "create_artifacts_for_analysis",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("disk down")))
    db = _session()
    try:
        res = asyncio.run(reports_router.summarize_problems(_summary_req(), db=db, user=User("alice")))
        assert res["suggestion"].startswith("多个核心问题")
        assert res["artifacts"] == []
        assert res["artifact_warnings"] == ["文件生成失败，请稍后重试"]
    finally:
        db.close()


def _call_followup(db, user, **overrides):
    kwargs = {
        "question": "请根据截图判断根因",
        "context": json.dumps({
            "analysis_id": "analysis-1",
            "scope": "已选问题 1 条",
            "summary": "处理器固件限速降频。",
            "report_markdown": "## 一、故障概览\n\n处理器固件限速降频。",
        }, ensure_ascii=False),
        "conversation_id": "",
        "history": "[]",
        "files": None,
        "db": db,
        "user": user,
    }
    kwargs.update(overrides)
    return asyncio.run(reports_router.followup_problem_summary(**kwargs))


def test_followup_deterministic_artifact_generation_without_model(monkeypatch):
    monkeypatch.setattr(reports_router, "_load_ai_config", lambda db: None)
    monkeypatch.setattr(reports_router, "FollowUpGenerator",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("model should not be called")))
    db = _session()
    try:
        res = _call_followup(
            db, User("alice"),
            question="请把当前分析结果生成 Markdown 文件和 HTML 文件",
        )
        assert len(res["artifacts"]) == 2
        assert {a["format"] for a in res["artifacts"]} == {"md", "html"}
        assert res["conversation_id"]
        assert all(a["conversation_id"] == res["conversation_id"] for a in res["artifacts"])
        assert all(a["analysis_id"] == "analysis-1" for a in res["artifacts"])
        assert "已根据当前分析结果生成 2 个文件" in res["answer"]
        assert list_owned_artifacts(db, "alice", conversation_id=res["conversation_id"])
        assert list_owned_artifacts(db, "bob", conversation_id=res["conversation_id"]) == []
    finally:
        db.close()


def test_followup_xlsx_requires_structured_problems(monkeypatch):
    monkeypatch.setattr(reports_router, "_load_ai_config", lambda db: None)
    db = _session()
    try:
        with pytest.raises(HTTPException) as exc:
            _call_followup(
                db, User("alice"),
                question="请把当前分析结果导出 Excel 问题清单",
            )
        assert exc.value.status_code == 400
        assert "缺少结构化问题清单" in exc.value.detail
    finally:
        db.close()


def test_followup_xlsx_uses_context_problems(monkeypatch):
    monkeypatch.setattr(reports_router, "_load_ai_config", lambda db: None)
    monkeypatch.setattr(reports_router, "FollowUpGenerator",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("model should not be called")))
    db = _session()
    try:
        context = json.dumps({
            "analysis_id": "analysis-1",
            "scope": "已选问题 1 条",
            "summary": "核心数据库容量风险。",
            "report_markdown": "## 一、故障概览\n\n核心数据库容量风险。",
            "problems": [{
                "source": "zabbix", "title": "磁盘空间不足", "level": "crit",
                "level_label": "严重", "hosts": "host-1", "value": "95%",
                "context": "核心业务", "time": "2026-12-23 10:00",
            }],
            "truncated": True,
        }, ensure_ascii=False)
        res = _call_followup(
            db, User("alice"),
            question="请把当前分析结果导出 Excel 问题清单",
            context=context,
        )
        assert len(res["artifacts"]) == 1
        artifact = res["artifacts"][0]
        assert artifact["format"] == "xlsx"
        assert artifact["kind"] == "spreadsheet"
        assert artifact["preview"]["type"] == "table"
        assert TRUNCATED_WARNING in artifact["warnings"]
        assert TRUNCATED_WARNING in res["answer"]
        assert res["artifact_warnings"] == [TRUNCATED_WARNING]
        row = db.query(AIArtifact).filter(AIArtifact.id == artifact["id"]).one()
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(resolve_storage_path(row.storage_path).read_bytes()))
        assert wb.sheetnames == ["统计概览", "问题清单", "报告摘要"]
    finally:
        db.close()


def test_followup_ordinary_question_still_calls_model_and_returns_no_artifacts(monkeypatch):
    calls = []

    class FakeGenerator:
        def __init__(self, *args, **kwargs):
            pass

        async def answer_with_tools(self, messages):
            calls.append(messages)
            self.last_finish_reason = ""
            self.last_truncated = False
            return "## 判断\n\n固件降频。", []

    monkeypatch.setattr(reports_router, "_load_ai_config", lambda db: CFG)
    monkeypatch.setattr(reports_router, "FollowUpGenerator", FakeGenerator)
    monkeypatch.setattr(reports_router, "get_mcp_clients", lambda: [])
    db = _session()
    try:
        res = _call_followup(db, User("alice"), question="请结合截图判断根因")
        assert calls and res["answer"].startswith("## 判断")
        assert res["artifacts"] == []
        assert res["analysis_id"] == "analysis-1"
    finally:
        db.close()


def test_followup_last_answer_artifact_uses_previous_answer(monkeypatch):
    class FakeGenerator:
        def __init__(self, *args, **kwargs):
            pass

        async def answer_with_tools(self, messages):
            self.last_finish_reason = ""
            self.last_truncated = False
            return "上一轮详细回答：磁盘写满导致数据库异常。", []

    monkeypatch.setattr(reports_router, "_load_ai_config", lambda db: CFG)
    monkeypatch.setattr(reports_router, "FollowUpGenerator", FakeGenerator)
    monkeypatch.setattr(reports_router, "get_mcp_clients", lambda: [])
    db = _session()
    try:
        first = _call_followup(db, User("alice"), question="先给一个判断")
        cid = first["conversation_id"]
        res = _call_followup(
            db, User("alice"),
            conversation_id=cid,
            question="把刚才的回答生成 Markdown 文件",
            context="{}",
        )
        assert len(res["artifacts"]) == 1
        row = db.query(AIArtifact).filter(AIArtifact.id == res["artifacts"][0]["id"]).one()
        content = resolve_storage_path(row.storage_path).read_text(encoding="utf-8")
        assert "上一轮详细回答" in content
        assert res["artifacts"][0]["conversation_id"] == cid
    finally:
        db.close()
