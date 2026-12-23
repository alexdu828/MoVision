"""报告与故障分析 AI 路由"""

import json
import logging
import uuid
from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models.models import SystemSetting
from app.routers.auth import TokenPayload, get_current_user
from app.services.ai.contract import (
    build_summary_markdown,
    normalize_suggestion_problem,
    normalize_summary_problem,
    summarize_problem_stats,
    MAX_SUGGESTION_LEN,
    MAX_SUMMARY_PROBLEMS,
)
from app.services.ai.followup import (
    FollowUpGenerator,
    FOLLOWUP_MIN_MAX_TOKENS,
    MAX_ANSWER_CHARS,
    MAX_FOLLOWUP_FILES,
    MAX_FOLLOWUP_IMAGES,
    MAX_QUESTION_CHARS,
    MAX_UPLOAD_BYTES,
    build_followup_system_prompt,
    build_followup_user_message,
    build_initial_followup_messages,
    followup_history_truncated,
    load_followup_session,
    parse_followup_attachment,
    save_followup_session,
)
from app.services.ai.artifact_renderer import (
    analysis_result_from_context,
    build_analysis_result,
    detect_artifact_request,
    normalize_format,
    wants_last_answer,
)
from app.services.ai.artifact_types import (
    ArtifactLimitError,
    ArtifactPathError,
    ArtifactSizeError,
    ArtifactSpec,
)
from app.services.ai.artifacts import create_artifacts_for_analysis
from app.services.ai.mcp import get_mcp_clients
from app.services.ai.tasks import BriefSuggestionGenerator, OverallSummaryGenerator, SUMMARY_MIN_MAX_TOKENS
from app.services.ai_analyzer import AIAnalyzer

logger = logging.getLogger(__name__)
router = APIRouter()


def _load_ai_config(db: Session):
    """从 SystemSetting 读取 AI 配置；总开关关闭或三件套不全返回 None（与报告层 _ai_ready 同口径）。"""
    from app.services.secret_box import decrypt_setting
    rows = {r.key: decrypt_setting(r.key, r.value) for r in db.query(SystemSetting).all()}
    if (rows.get("ai_enabled") or "").strip().lower() != "true":
        return None
    api_url = (rows.get("ai_api_url") or "").strip()
    api_key = (rows.get("ai_api_key") or "").strip()
    model = (rows.get("ai_model") or "").strip()
    if not (api_url and api_key and model):
        return None
    timeout = (rows.get("ai_timeout") or 60) or 60
    max_tokens = (rows.get("ai_max_tokens") or 600) or 600
    temperature = (rows.get("ai_temperature") or 0.3) or 0.3
    try:
        timeout = int(timeout)
    except (TypeError, ValueError):
        timeout = 60
    try:
        max_tokens = int(max_tokens)
    except (TypeError, ValueError):
        max_tokens = 600
    try:
        temperature = float(temperature)
    except (TypeError, ValueError):
        temperature = 0.3
    return {
        "api_url": api_url,
        "api_key": api_key,
        "model": model,
        "timeout": timeout,
        "max_tokens": max_tokens,
        "temperature": temperature,
    }


def _artifact_owner(user) -> str:
    return getattr(user, "sub", "") or ""


def _artifact_warning(exc: Exception) -> str:
    if isinstance(exc, (ArtifactLimitError, ArtifactSizeError, ArtifactPathError)):
        return str(exc)
    return "文件生成失败，请稍后重试"


def _parse_artifact_formats(raw_formats: list[str] | None) -> list[str]:
    """规范化初始分析请求的格式列表；默认保持阶段三的 md+html。"""
    formats: list[str] = []
    for raw in raw_formats or []:
        try:
            fmt = normalize_format(str(raw))
        except ArtifactLimitError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        if fmt not in formats:
            formats.append(fmt)
    if not formats:
        return ["md", "html"]
    return formats[: max(1, int(settings.ARTIFACT_MAX_PER_TURN))]


def _load_ai_config_for_scene(db: Session, scene: str = ""):
    """场景化 AI 配置：followup 受独立开关 ai_followup_enabled 控制。"""
    cfg = _load_ai_config(db)
    if cfg is None:
        return None
    if scene == "followup" and db is not None:
        from app.services.secret_box import decrypt_setting
        row = db.query(SystemSetting).filter(SystemSetting.key == "ai_followup_enabled").first()
        val = decrypt_setting(row.key, row.value) if row else ""
        if (val or "true").strip().lower() == "false":
            return None
    return cfg


class ZabbixProblemAIReq(BaseModel):
    """聚合后的 Zabbix 当前问题（点击「AI 分析」按钮时提交，按问题名聚合）。"""
    name: str = ""
    severity_label: str = ""
    hosts: list = []
    count: int = 1


class ProblemSummaryItem(BaseModel):
    """故障分析问题清单的一行（巡检报告问题或 Zabbix 聚合问题）。"""
    source: str = "patrol"
    title: str = ""
    level: str = "info"
    level_label: str = ""
    hosts: str = ""
    value: str = ""
    context: str = ""
    time: str = ""


class ProblemSummaryReq(BaseModel):
    """整体分析请求：前端已按「选中优先，否则当前筛选结果」收敛问题范围。"""
    problems: list[ProblemSummaryItem] = []
    # 截断后「继续生成」：上一次已生成的 Markdown 报告正文
    continue_from: str = ""
    # 本次分析范围（用于文件元数据与追问上下文）
    scope: str = ""
    # 初步分析确定性生成的文件格式；留空保持 md+html
    formats: list[str] = []


@router.post("/zabbix-problems/ai-analyze")
async def analyze_zabbix_problem(
    body: ZabbixProblemAIReq,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """按需 AI 分析单条 Zabbix 当前问题（惰性调用：仅在用户点击「AI 分析」按钮时触发）。

    与巡检报告落库的「一句话建议」共用同一契约（app.services.ai.contract）：
    同一个 BriefSuggestionGenerator + 同一个 prompt 模板 + 同一个 severity 归一
    + 同一个截断长度，保证两处建议口径一致。失败兜底「AI 未配置 / AI 分析失败」。
    """
    cfg = _load_ai_config(db)
    if cfg is None:
        raise HTTPException(status_code=400, detail="AI 未启用或未配置，请在「系统设置 → AI 分析」中开启并配置模型后重试")

    # 归一为统一契约输入（面板态 → 规范字段）
    norm = normalize_suggestion_problem({
        "severity_label": body.severity_label,
        "name": body.name,
        "hosts": body.hosts,
        "count": body.count,
    })
    generator = BriefSuggestionGenerator(
        cfg["api_url"], cfg["api_key"], cfg["model"],
        temperature=cfg["temperature"], max_tokens=cfg["max_tokens"], timeout=cfg["timeout"],
    )
    try:
        detail = await generator.generate_one(norm)
    except Exception as e:
        logger.warning("Zabbix 问题 AI 分析失败: %s", e)
        raise HTTPException(status_code=502, detail=f"AI 分析失败，请检查系统设置中的 AI 模型配置: {e}")
    if not detail:
        raise HTTPException(status_code=502, detail="AI 未返回有效建议，请检查系统设置中的 AI 模型配置")
    return {"suggestion": (detail.get("summary") or "")[:MAX_SUGGESTION_LEN], "detail": detail}


@router.post("/problems/ai-summary")
async def summarize_problems(
    body: ProblemSummaryReq,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """对故障分析问题清单中筛选/选中的问题生成整体分析（非逐条清单）。

    输入范围由前端决定：有勾选时用勾选问题，否则用当前筛选结果；
    后端做字段裁剪与统计，要求模型归并共性根因、风险链和处置优先级。
    """
    cfg = _load_ai_config(db)
    if cfg is None:
        raise HTTPException(status_code=400, detail="AI 未启用或未配置，请在「系统设置 → AI 分析」中开启并配置模型后重试")
    raw_items = [p.model_dump() for p in body.problems if (p.title or "").strip()]
    if not raw_items:
        raise HTTPException(status_code=400, detail="请先筛选或勾选至少一条问题，再生成整体汇总")
    if len(raw_items) > MAX_SUMMARY_PROBLEMS:
        raise HTTPException(status_code=400,
                            detail=f"一次整体分析最多支持 {MAX_SUMMARY_PROBLEMS} 条问题，请缩小筛选范围或减少勾选")
    problems = [normalize_summary_problem(x) for x in raw_items]
    stats = summarize_problem_stats(problems)
    requested_formats = _parse_artifact_formats(body.formats)
    generator = OverallSummaryGenerator(
        cfg["api_url"], cfg["api_key"], cfg["model"],
        temperature=cfg["temperature"], max_tokens=max(cfg["max_tokens"], SUMMARY_MIN_MAX_TOKENS),
        timeout=cfg["timeout"],
    )
    continue_from = (body.continue_from or "").strip()
    if continue_from:
        detail = await generator.generate(problems, stats, continue_from=continue_from)
    else:
        detail = await generator.generate(problems, stats)
    if not detail or not (detail.get("summary") or "").strip():
        raise HTTPException(status_code=502, detail="AI 未返回有效汇总，请检查系统设置中的 AI 模型配置")
    # 统一将结构化结果归一化为标准 Markdown 故障链报告，再走现有白名单转换；
    # 前端仍会经 DOMPurify 兜底消毒后渲染。
    report_markdown = build_summary_markdown(detail)
    detail["report_markdown"] = report_markdown
    report_html = AIAnalyzer(
        cfg["api_url"], cfg["api_key"], cfg["model"],
    )._markdown_to_html(report_markdown)
    analysis_id = uuid.uuid4().hex
    artifacts: list[dict] = []
    artifact_warnings: list[str] = []
    owner = _artifact_owner(user)
    if db is not None and owner:
        try:
            result = build_analysis_result(
                analysis_id=analysis_id,
                markdown_report=report_markdown,
                summary=detail["summary"],
                scope=(body.scope or "").strip(),
                risk_level=str(detail.get("risk_level") or ""),
                stats=stats,
                problems=problems,
                truncated=bool(detail.get("truncated")),
                finish_reason=str(detail.get("finish_reason") or ""),
                warnings=[],
            )
            specs = [
                ArtifactSpec(
                    kind="spreadsheet" if fmt == "xlsx" else "document",
                    format=fmt,
                    title="深度根因分析问题清单" if fmt == "xlsx" else "深度根因分析报告",
                    source_ref="selected_problems" if fmt == "xlsx" else "summary_report",
                    dataset_ref="selected_problems" if fmt == "xlsx" else "",
                )
                for fmt in requested_formats
            ]
            refs = create_artifacts_for_analysis(
                db,
                owner,
                result,
                specs,
            )
            artifacts = [ref.to_dict() for ref in refs]
        except Exception as exc:
            logger.warning("初步分析 Artifact 生成失败 analysis_id=%s: %s", analysis_id, exc)
            artifact_warnings.append(_artifact_warning(exc))
    return {
        "suggestion": detail["summary"],
        "detail": detail,
        "stats": stats,
        "html": report_html,
        "truncated": bool(detail.get("truncated")),
        "finish_reason": detail.get("finish_reason") or "",
        "truncated_reason": detail.get("truncated_reason") or "",
        "analysis_id": analysis_id,
        "artifacts": artifacts,
        "artifact_warnings": artifact_warnings,
    }


@router.post("/problems/ai-summary/followup")
async def followup_problem_summary(
    question: str = Form(""),
    context: str = Form("{}"),
    conversation_id: str = Form(""),
    history: str = Form("[]"),
    files: Optional[List[UploadFile]] = File(default=None),
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """基于初步深度根因分析结果继续追问，支持图片与文本类附件证据。

    - 图片走 OpenAI 兼容多模态 image_url（需当前模型支持视觉）；
    - 日志/配置/CSV 等文本附件提取文本后随本次追问发送；
    - 返回 answer（Markdown）与经白名单转换的 html，前端仍经 DOMPurify 消毒。
    """
    q = (question or "").strip()
    if len(q) > MAX_QUESTION_CHARS:
        raise HTTPException(status_code=400, detail=f"追问内容不能超过 {MAX_QUESTION_CHARS} 字")
    uploads = files or []
    if len(uploads) > MAX_FOLLOWUP_FILES:
        raise HTTPException(status_code=400, detail=f"一次追问最多上传 {MAX_FOLLOWUP_FILES} 个附件")
    if not q and not uploads:
        raise HTTPException(status_code=400, detail="请输入追问内容或上传附件")

    try:
        context_obj = json.loads(context) if context else {}
    except Exception:
        raise HTTPException(status_code=400, detail="初步分析上下文格式无效")
    if not isinstance(context_obj, dict):
        raise HTTPException(status_code=400, detail="初步分析上下文格式无效")
    try:
        history_items = json.loads(history) if history else []
    except Exception:
        history_items = []
    if not isinstance(history_items, list):
        history_items = []

    attachments: list = []
    image_count = 0
    for upload in uploads:
        name = upload.filename or "附件"
        try:
            data = await upload.read(MAX_UPLOAD_BYTES + 1)
        except Exception:
            raise HTTPException(status_code=400, detail=f"读取附件「{name}」失败")
        if len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=400, detail=f"附件「{name}」超过 5MB 限制")
        try:
            att = parse_followup_attachment(name, upload.content_type or "", data)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        if att["kind"] == "image":
            image_count += 1
            if image_count > MAX_FOLLOWUP_IMAGES:
                raise HTTPException(status_code=400, detail=f"一次追问最多上传 {MAX_FOLLOWUP_IMAGES} 张图片")
        attachments.append(att)

    owner = getattr(user, "sub", "") or ""
    system_prompt = build_followup_system_prompt(context_obj)
    stored_cid = (conversation_id or "").strip()
    stored_messages = load_followup_session(stored_cid, owner) if stored_cid else None
    history_truncated = False
    if stored_messages is not None:
        messages = stored_messages
        cid = stored_cid
    else:
        history_truncated = followup_history_truncated(history_items)
        messages = build_initial_followup_messages(system_prompt, history_items)
        cid = ""
    messages.append(build_followup_user_message(q, attachments))

    # 确定性文件生成：识别明确的「生成/导出/下载 + 格式」请求，直接由后端渲染，
    # 不依赖模型是否支持工具调用；阶段三不引入 ReAct。
    formats = detect_artifact_request(q)
    if formats:
        source_ref = "last_answer" if wants_last_answer(q) else "summary_report"
        last_answer = ""
        if source_ref == "last_answer":
            for item in reversed(messages[:-1]):
                if (
                    isinstance(item, dict)
                    and item.get("role") == "assistant"
                    and isinstance(item.get("content"), str)
                    and item["content"].strip()
                ):
                    last_answer = item["content"].strip()
                    break
        try:
            result = analysis_result_from_context(
                context_obj,
                analysis_id=(context_obj.get("analysis_id") or "").strip(),
                last_answer=last_answer,
                source_ref=source_ref,
            )
            if not result.analysis_id:
                result.analysis_id = uuid.uuid4().hex
            # 新建会话先落一次用户消息，确保 Artifact 能关联到本次 conversation_id。
            if not cid:
                cid = save_followup_session("", owner, messages)
            title = "追问回答" if source_ref == "last_answer" else "深度根因分析报告"
            specs = [
                ArtifactSpec(
                    kind="spreadsheet" if fmt == "xlsx" else "document",
                    format=fmt,
                    title="深度根因分析问题清单" if fmt == "xlsx" else title,
                    source_ref=source_ref,
                    filename="",
                    dataset_ref="selected_problems" if fmt == "xlsx" else "",
                )
                for fmt in formats[: max(1, int(settings.ARTIFACT_MAX_PER_TURN))]
            ]
            refs = create_artifacts_for_analysis(
                db,
                owner,
                result,
                specs,
                conversation_id=cid,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except ArtifactSizeError as exc:
            raise HTTPException(status_code=413, detail=str(exc))
        except ArtifactLimitError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except ArtifactPathError as exc:
            logger.warning("追问 Artifact 路径校验失败: %s", exc)
            raise HTTPException(status_code=400, detail="文件生成失败，请稍后重试")
        except Exception as exc:
            logger.exception("追问确定性文件生成失败: %s", exc)
            raise HTTPException(status_code=500, detail="文件生成失败，请稍后重试")
        names = "、".join(ref.filename for ref in refs)
        warnings: list[str] = []
        for ref in refs:
            for warning in ref.warnings:
                if warning not in warnings:
                    warnings.append(warning)
        answer = f"已根据当前分析结果生成 {len(refs)} 个文件：{names}。可在下方文件卡片中查看或下载。"
        if warnings:
            answer += "\n\n> 注意：" + "；".join(warnings)
        messages.append({"role": "assistant", "content": answer})
        cid = save_followup_session(cid, owner, messages)
        answer_html = AIAnalyzer("", "", "")._markdown_to_html(answer)
        return {
            "conversation_id": cid,
            "answer": answer,
            "html": answer_html,
            "tool_calls": [],
            "mcp_available": False,
            "truncated": bool(result.truncated),
            "finish_reason": result.finish_reason,
            "truncated_reason": "model_length" if result.truncated else "",
            "history_truncated": history_truncated,
            "analysis_id": result.analysis_id,
            "artifacts": [ref.to_dict() for ref in refs],
            "artifact_warnings": warnings,
        }

    cfg = _load_ai_config_for_scene(db, "followup")
    if cfg is None:
        raise HTTPException(status_code=400, detail="AI 追问未启用或未配置，请在 「系统设置 → AI 分析」中开启并配置模型后重试")

    mcp_clients = get_mcp_clients()
    generator = FollowUpGenerator(
        cfg["api_url"], cfg["api_key"], cfg["model"],
        temperature=cfg["temperature"], max_tokens=max(cfg["max_tokens"], FOLLOWUP_MIN_MAX_TOKENS),
        timeout=cfg["timeout"], mcp_clients=mcp_clients,
    )
    try:
        answer, tool_calls = await generator.answer_with_tools(messages)
    except Exception as exc:
        logger.warning("深度根因分析追问失败: %s", exc)
        hints = []
        if image_count:
            hints.append("当前模型可能不支持图片输入，请更换支持视觉的模型或改用文本附件")
        if mcp_clients:
            hints.append("当前模型可能不支持工具调用（tools），请更换支持 Function Calling 的模型")
        hint = f"；{'；'.join(hints)}" if hints else ""
        raise HTTPException(status_code=502, detail=f"追问失败：{exc}{hint}")
    if not answer:
        raise HTTPException(status_code=502, detail="AI 未返回有效回答，请检查系统设置中的 AI 模型配置后重试")

    if tool_calls and db is not None:
        from app.services.ai.mcp_audit import record_mcp_call
        for call in tool_calls:
            if not isinstance(call, dict):
                continue
            record_mcp_call(
                db,
                server=str(call.get("server") or ""),
                tool=str(call.get("tool") or ""),
                scene="followup",
                arguments=call.get("arguments"),
                success=not bool(call.get("error")),
                result=call.get("result"),
                error=str(call.get("error") or ""),
                duration_ms=int(call.get("duration_ms") or 0),
                operator=owner,
            )
        db.commit()

    finish_reason = str(getattr(generator, "last_finish_reason", "") or "")
    model_truncated = bool(getattr(generator, "last_truncated", False)) or finish_reason == "length"
    truncated = model_truncated
    truncated_reason = "model_length" if model_truncated else ""
    if len(answer) > MAX_ANSWER_CHARS:
        answer = answer[:MAX_ANSWER_CHARS]
        truncated = True
        truncated_reason = "char_limit"
    messages.append({"role": "assistant", "content": answer})
    cid = save_followup_session(cid, owner, messages)
    answer_html = AIAnalyzer(
        cfg["api_url"], cfg["api_key"], cfg["model"],
    )._markdown_to_html(answer)
    return {
        "conversation_id": cid,
        "answer": answer,
        "html": answer_html,
        "tool_calls": tool_calls,
        "mcp_available": bool(mcp_clients),
        "truncated": truncated,
        "finish_reason": finish_reason,
        "truncated_reason": truncated_reason,
        "history_truncated": history_truncated,
        "analysis_id": str(context_obj.get("analysis_id") or ""),
        "artifacts": [],
    }
