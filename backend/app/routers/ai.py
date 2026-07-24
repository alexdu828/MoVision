"""AI 建议状态查询路由

对外暴露进程内 AI 建议生成状态，供前端轮询某条巡检结果是否已生成建议。
状态来自 AISuggestionTaskRegistry（仅 pending/done/failed，不落库）。
"""

from fastapi import APIRouter, Depends, Query

from app.routers.auth import get_current_user, TokenPayload
from app.services.ai.tasks import AISuggestionTaskRegistry

router = APIRouter()


@router.get("/suggestions/status")
async def get_suggestion_status(
    result_ids: str = Query("", description="逗号分隔的 result_id 列表，如 1,2,3"),
    user: TokenPayload = Depends(get_current_user),
):
    """查询若干巡检结果的 AI 建议生成状态。

    返回 {statuses: {result_id: "pending"|"done"|"failed"}}；
    未登记项（含进程重启后）默认 pending。
    """
    ids: list[int] = []
    if result_ids:
        for part in result_ids.split(","):
            part = part.strip()
            if part.isdigit():
                ids.append(int(part))
    statuses = AISuggestionTaskRegistry.get_status(ids)
    return {"statuses": statuses}
