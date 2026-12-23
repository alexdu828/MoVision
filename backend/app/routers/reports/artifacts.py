"""AI Artifact 下载、预览、列表与过期清理路由（阶段三）。"""

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.database import get_db
from app.routers.auth import TokenPayload, get_current_user
from app.services.ai.artifact_types import (
    ArtifactExpiredError,
    ArtifactNotFoundError,
    ArtifactPathError,
)
from app.services.ai.artifacts import (
    artifact_to_ref,
    build_preview_html,
    cleanup_expired_artifacts,
    get_owned_artifact,
    list_owned_artifacts,
    preview_type_for_format,
)

router = APIRouter()


def _owner(user: TokenPayload | None) -> str:
    return getattr(user, "sub", "") or ""


@router.get("/artifacts")
def list_artifacts(
    analysis_id: str = "",
    conversation_id: str = "",
    limit: int = 50,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """列出当前用户仍有效的 Artifact（跨会话持久化入口）。"""
    owner = _owner(user)
    cleanup_expired_artifacts(db, owner=owner)
    items = list_owned_artifacts(
        db,
        owner,
        analysis_id=(analysis_id or "").strip(),
        conversation_id=(conversation_id or "").strip(),
        limit=limit,
    )
    return {"items": [item.to_dict() for item in items], "total": len(items)}


@router.post("/artifacts/cleanup")
def cleanup_artifacts(
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """清理当前用户已过期的 Artifact 文件。"""
    result = cleanup_expired_artifacts(db, owner=_owner(user))
    return result


@router.get("/artifacts/{artifact_id}/preview")
def preview_artifact(
    artifact_id: str,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """返回经白名单消毒的 HTML 预览文档（前端使用 sandbox iframe/srcdoc 渲染）。"""
    try:
        row, _path = get_owned_artifact(db, _owner(user), artifact_id)
    except ArtifactExpiredError as exc:
        raise HTTPException(status_code=410, detail=str(exc))
    except ArtifactNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ArtifactPathError:
        raise HTTPException(status_code=404, detail="Artifact 文件不可用")
    preview_type = preview_type_for_format(row.format)
    return {
        "artifact": artifact_to_ref(row).to_dict(),
        "html": build_preview_html(row),
        "preview_type": preview_type,
        "preview": row.preview_json if row.format == "xlsx" else None,
    }


@router.get("/artifacts/{artifact_id}/download")
def download_artifact(
    artifact_id: str,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """下载当前用户的 Artifact；真实存储路径由服务端解析并校验根目录包含关系。"""
    try:
        row, path = get_owned_artifact(db, _owner(user), artifact_id)
    except ArtifactExpiredError as exc:
        raise HTTPException(status_code=410, detail=str(exc))
    except ArtifactNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ArtifactPathError:
        raise HTTPException(status_code=404, detail="Artifact 文件不可用")
    return FileResponse(
        path=str(path),
        media_type=row.mime,
        filename=row.filename,
        headers={"Cache-Control": "private, no-store"},
    )
