"""Artifact 受控存储与持久化服务（阶段三最小闭环）。

安全边界：
- 真实存储路径由服务端生成，仅使用 Artifact ID + 日期目录，不信任模型/前端路径；
- 读写前对 ``storage_path`` 做根目录包含校验，拒绝路径穿越与符号链接逃逸；
- 下载/预览/列表都按 ``owner`` 过滤，跨用户不可见；
- 创建前校验单文件大小、单轮数量、单用户活跃数量与 TTL。
"""

from __future__ import annotations

import logging
import os
import re
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy.orm import Session

from app.config import settings
from app.models.models import AIArtifact
from app.services.ai.artifact_renderer import (
    build_download_only_document,
    build_xlsx_preview_document,
    default_filename,
    normalize_format,
    render_artifact,
)
from app.services.ai.artifact_types import (
    AnalysisResult,
    ArtifactExpiredError,
    ArtifactLimitError,
    ArtifactNotFoundError,
    ArtifactPathError,
    ArtifactRef,
    ArtifactSizeError,
    ArtifactSpec,
)

logger = logging.getLogger(__name__)

API_PREFIX = "/api/v1/reports/artifacts"
_UNSAFE_FILENAME_RE = re.compile(r'[\x00-\x1f\x7f<>:"/\\|?*]+')
_MAX_FILENAME_LEN = 120


def artifact_root() -> Path:
    """受控存储根目录（绝对路径）。"""
    return Path(settings.ARTIFACT_DIR).expanduser().resolve()


def _ensure_root() -> Path:
    root = artifact_root()
    root.mkdir(parents=True, exist_ok=True)
    return root


def resolve_storage_path(relative_path: str) -> Path:
    """把数据库中的相对路径解析到根目录内；越界一律拒绝。"""
    raw = (relative_path or "").strip()
    if not raw:
        raise ArtifactPathError("Artifact 存储路径为空")
    rel = Path(raw)
    if rel.is_absolute() or ".." in rel.parts:
        raise ArtifactPathError("Artifact 存储路径非法")
    root = artifact_root()
    candidate = (root / rel).resolve()
    if candidate == root or root not in candidate.parents:
        raise ArtifactPathError("Artifact 存储路径越界")
    return candidate


def sanitize_filename(name: str, fallback: str = "artifact.md") -> str:
    """清理展示/下载文件名：只保留文件名部分并移除控制字符与路径分隔符。"""
    raw = (name or "").strip().replace("\\", "/")
    base = Path(raw).name if raw else ""
    base = _UNSAFE_FILENAME_RE.sub("_", base).strip(" .")
    if not base or base in (".", ".."):
        base = fallback
    if len(base) > _MAX_FILENAME_LEN:
        stem, dot, ext = base.rpartition(".")
        if dot and ext and len(ext) <= 10:
            keep = _MAX_FILENAME_LEN - len(ext) - 1
            base = (stem[:keep] or "artifact") + "." + ext
        else:
            base = base[:_MAX_FILENAME_LEN]
    return base


def _artifact_id() -> str:
    return uuid.uuid4().hex


def preview_type_for_format(fmt: str) -> str:
    value = (fmt or "").strip().lower()
    if value in ("pdf", "docx"):
        return "download_only"
    if value == "xlsx":
        return "table"
    return "html"


def _urls(artifact_id: str, fmt: str = "") -> tuple[dict, str]:
    preview = {
        "type": preview_type_for_format(fmt),
        "url": f"{API_PREFIX}/{artifact_id}/preview",
    }
    download = f"{API_PREFIX}/{artifact_id}/download"
    return preview, download


def artifact_to_ref(row: AIArtifact) -> ArtifactRef:
    preview, download = _urls(row.id, row.format)
    return ArtifactRef(
        id=row.id,
        kind=row.kind,
        format=row.format,
        filename=row.filename,
        mime=row.mime,
        size_bytes=int(row.size_bytes or 0),
        status=row.status,
        preview=preview,
        download_url=download,
        created_at=row.created_at.isoformat() if row.created_at else "",
        expires_at=row.expires_at.isoformat() if row.expires_at else "",
        warnings=list(row.warnings_json or []),
        analysis_id=row.analysis_id or "",
        conversation_id=row.conversation_id or "",
        title=row.title or "",
    )


def _write_bytes(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    try:
        with open(tmp, "wb") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _active_artifact_count(db: Session, owner: str) -> int:
    now = datetime.now()
    return (
        db.query(AIArtifact)
        .filter(
            AIArtifact.owner == owner,
            AIArtifact.status == "ready",
            (AIArtifact.expires_at.is_(None)) | (AIArtifact.expires_at > now),
        )
        .count()
    )


def create_artifacts_for_analysis(
    db: Session,
    owner: str,
    result: AnalysisResult,
    specs: list[ArtifactSpec],
    *,
    conversation_id: str = "",
) -> list[ArtifactRef]:
    """按 specs 确定性渲染并持久化 Artifact；任一失败则回滚本批。"""
    if db is None:
        raise ArtifactLimitError("Artifact 持久化需要数据库会话")
    specs = list(specs)
    if not specs:
        return []
    if len(specs) > settings.ARTIFACT_MAX_PER_TURN:
        raise ArtifactLimitError(f"单次最多生成 {settings.ARTIFACT_MAX_PER_TURN} 个文件")

    # 先清理本人过期文件，避免过期记录占用数量上限
    try:
        cleanup_expired_artifacts(db, owner=owner)
    except Exception as exc:  # 清理失败不阻断创建
        logger.warning("创建 Artifact 前清理过期文件失败: %s", exc)

    now = datetime.now()
    expires_at = now + timedelta(hours=max(1, int(settings.ARTIFACT_TTL_HOURS)))
    root = _ensure_root()
    written: list[Path] = []
    rows: list[AIArtifact] = []
    base_count = _active_artifact_count(db, owner)
    try:
        for spec in specs:
            rendered = render_artifact(result, spec)
            if len(rendered.content) > settings.ARTIFACT_MAX_BYTES:
                raise ArtifactSizeError(
                    f"文件「{rendered.filename}」超过单文件大小限制"
                    f"（{settings.ARTIFACT_MAX_BYTES // 1024}KB）"
                )
            if base_count + len(rows) >= settings.ARTIFACT_MAX_PER_USER:
                raise ArtifactLimitError(
                    f"当前用户文件数量已达上限（{settings.ARTIFACT_MAX_PER_USER} 个），请清理过期文件后重试"
                )

            artifact_id = _artifact_id()
            fmt = normalize_format(rendered.format)
            filename = sanitize_filename(
                spec.filename or rendered.filename or default_filename(result.title, fmt, now),
                fallback=f"artifact.{fmt}",
            )
            relative = f"{now.strftime('%Y%m%d')}/{artifact_id}.{rendered.extension}"
            path = resolve_storage_path(relative)
            if root not in path.parents:
                raise ArtifactPathError("Artifact 存储路径越界")
            _write_bytes(path, rendered.content)
            written.append(path)

            row = AIArtifact(
                id=artifact_id,
                owner=owner,
                analysis_id=(result.analysis_id or "").strip()[:64],
                conversation_id=(conversation_id or "").strip()[:64],
                kind=rendered.kind,
                format=fmt,
                title=(spec.title or result.title or "深度根因分析报告")[:200],
                filename=filename,
                mime=rendered.mime,
                size_bytes=len(rendered.content),
                status="ready",
                storage_path=relative,
                preview_json=(
                    rendered.preview_json
                    if rendered.preview_json is not None
                    else {"body_html": rendered.preview_body_html}
                ),
                warnings_json=rendered.warnings,
                created_at=now,
                expires_at=expires_at,
            )
            db.add(row)
            rows.append(row)
        db.commit()
        for row in rows:
            db.refresh(row)
        return [artifact_to_ref(row) for row in rows]
    except Exception:
        db.rollback()
        for path in written:
            try:
                path.unlink()
            except OSError:
                pass
        raise


def cleanup_expired_artifacts(db: Session, *, owner: str | None = None, commit: bool = True) -> dict[str, int]:
    """把已过期的 ready Artifact 标记为 expired 并删除磁盘文件。"""
    if db is None:
        return {"expired": 0, "files_removed": 0}
    now = datetime.now()
    query = db.query(AIArtifact).filter(
        AIArtifact.status == "ready",
        AIArtifact.expires_at.isnot(None),
        AIArtifact.expires_at <= now,
    )
    if owner is not None:
        query = query.filter(AIArtifact.owner == owner)
    rows = query.all()
    expired = 0
    files_removed = 0
    for row in rows:
        try:
            path = resolve_storage_path(row.storage_path)
            if path.exists() and path.is_file():
                path.unlink()
                files_removed += 1
        except Exception as exc:
            logger.warning("清理 Artifact 文件失败 id=%s: %s", row.id, exc)
        row.status = "expired"
        expired += 1
    if expired and commit:
        db.commit()
    elif expired and not commit:
        db.flush()
    return {"expired": expired, "files_removed": files_removed}


def list_owned_artifacts(
    db: Session,
    owner: str,
    *,
    analysis_id: str = "",
    conversation_id: str = "",
    limit: int = 50,
) -> list[ArtifactRef]:
    """列出当前用户仍可用的 Artifact（按创建时间倒序）。"""
    if db is None:
        return []
    now = datetime.now()
    query = db.query(AIArtifact).filter(
        AIArtifact.owner == owner,
        AIArtifact.status == "ready",
        (AIArtifact.expires_at.is_(None)) | (AIArtifact.expires_at > now),
    )
    if analysis_id:
        query = query.filter(AIArtifact.analysis_id == analysis_id)
    if conversation_id:
        query = query.filter(AIArtifact.conversation_id == conversation_id)
    safe_limit = max(1, min(int(limit or 50), 100))
    rows = query.order_by(AIArtifact.created_at.desc(), AIArtifact.id.desc()).limit(safe_limit).all()
    return [artifact_to_ref(row) for row in rows]


def get_owned_artifact(
    db: Session,
    owner: str,
    artifact_id: str,
) -> tuple[AIArtifact, Path]:
    """按用户归属获取可下载 Artifact；过期/缺失/越界分别报错。"""
    if db is None:
        raise ArtifactNotFoundError("Artifact 不存在")
    row = (
        db.query(AIArtifact)
        .filter(AIArtifact.id == artifact_id, AIArtifact.owner == owner)
        .first()
    )
    if row is None:
        raise ArtifactNotFoundError("Artifact 不存在")
    now = datetime.now()
    if row.status == "expired" or (row.expires_at is not None and row.expires_at <= now):
        if row.status != "expired":
            row.status = "expired"
            try:
                path = resolve_storage_path(row.storage_path)
                if path.exists() and path.is_file():
                    path.unlink()
            except Exception as exc:
                logger.warning("过期 Artifact 文件清理失败 id=%s: %s", row.id, exc)
            db.commit()
        raise ArtifactExpiredError("文件已过期，请重新生成")
    if row.status != "ready":
        raise ArtifactNotFoundError("Artifact 不可用")
    try:
        path = resolve_storage_path(row.storage_path)
    except ArtifactPathError:
        logger.warning("Artifact 存储路径越界 id=%s path=%s", row.id, row.storage_path)
        raise ArtifactNotFoundError("Artifact 文件不可用")
    if not path.exists() or not path.is_file():
        row.status = "expired"
        db.commit()
        raise ArtifactNotFoundError("Artifact 文件已失效，请重新生成")
    return row, path


def build_preview_html(row: AIArtifact) -> str:
    """按格式重建安全预览 HTML；PDF/DOCX 仅返回下载提示，不伪造缩略图。"""
    from app.services.ai.artifact_renderer import build_html_document, sanitize_html_fragment

    preview = row.preview_json if isinstance(row.preview_json, dict) else {}
    fmt = (row.format or "").strip().lower()
    if fmt == "xlsx":
        return build_xlsx_preview_document(row.title or "表格预览", preview)
    if fmt in ("pdf", "docx"):
        return build_download_only_document(row.title or "文件预览", row.filename or "", fmt)
    body_html = preview.get("body_html") or ""
    return build_html_document(row.title or "文件预览", sanitize_html_fragment(body_html))
