"""汇总分析计划路由（v1.5.0 P1：CRUD 与校验）。

计划的职责模型：面向汇报（关联哪些模板、什么周期、几点发、发给谁）。
P1 仅提供数据层能力；保存时自动编排执行任务（ensure_plan_jobs）与到点生成
计划报告的管线在 P2 接入，届时本路由的 create/update/delete 将联动调度器。
P2 业务巡检：巡检对象双轨 target_type=templates（设备模板组）/ chain（业务链）。

设计文档：docs/汇总分析计划改造方案.md
"""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.models import BizChain, InspectionTemplate, ReportPlan
from app.routers.auth import get_current_user, require_role, TokenPayload
from app.schemas.schemas import ReportPlanCreate, ReportPlanUpdate, ReportPlanOut

router = APIRouter()


def _plan_out(db: Session, plan: ReportPlan) -> dict:
    """组装输出：补模板名与跨计划引用提示（允许引用，仅提醒不互斥）；
    chain 计划模板列表恒为空，附带业务链名。"""
    target_type = plan.target_type or "templates"
    ids = (plan.template_ids or []) if target_type == "templates" else []
    names = {}
    if ids:
        for t in db.query(InspectionTemplate.id, InspectionTemplate.name) \
                .filter(InspectionTemplate.id.in_(ids)).all():
            names[t.id] = t.name
    shared = []
    if ids:
        others = db.query(ReportPlan).filter(ReportPlan.id != plan.id,
                                             ReportPlan.target_type == "templates").all()
        for tid in ids:
            hit = [p.name for p in others if tid in (p.template_ids or [])]
            if hit:
                shared.append({"template_id": tid,
                               "template_name": names.get(tid, str(tid)),
                               "other_plans": hit})
    chain_name = ""
    if target_type == "chain" and plan.chain_id:
        chain = db.query(BizChain).filter(BizChain.id == plan.chain_id).first()
        chain_name = chain.name if chain else f"#{plan.chain_id}(已删除)"
    elif target_type == "chain":
        # 孤儿链计划：链删除后 FK SET NULL 置空 chain_id（0020 设计保留历史），
        # 跨字段校验已下移至 ReportPlanCreate，此处明示状态而非 500。
        chain_name = "业务链已删除"
    return {
        "id": plan.id,
        "name": plan.name,
        "description": plan.description or "",
        "template_ids": ids,
        "target_type": target_type,
        "chain_id": plan.chain_id,
        "period_type": plan.period_type,
        "send_time": plan.send_time,
        "day_of_week": plan.day_of_week or [0],
        "day_of_month": plan.day_of_month or [1],
        "exec_lead_minutes": plan.exec_lead_minutes if plan.exec_lead_minutes is not None else 60,
        "notify_method": plan.notify_method or "",
        "notify_target": plan.notify_target or "",
        "enabled": bool(plan.enabled),
        "created_at": plan.created_at,
        "updated_at": plan.updated_at,
        "template_names": [names.get(i, f"#{i}(已删除)") for i in ids],
        "shared_templates": shared,
        "chain_name": chain_name,
    }


def _validate_templates(db: Session, template_ids: list[int]) -> None:
    found = {t.id for t in db.query(InspectionTemplate.id)
             .filter(InspectionTemplate.id.in_(template_ids)).all()}
    missing = [i for i in template_ids if i not in found]
    if missing:
        raise HTTPException(status_code=400, detail=f"模板不存在: {missing}")


def _validate_chain(db: Session, chain_id: int | None) -> None:
    """chain 计划校验：chain_id 必填且业务链存在。"""
    if not chain_id:
        raise HTTPException(status_code=400, detail="target_type=chain 时 chain_id 必填")
    if not db.query(BizChain.id).filter(BizChain.id == chain_id).first():
        raise HTTPException(status_code=400, detail=f"业务链不存在: {chain_id}")


def _validate_notify(db: Session, notify_method: str, notify_target: str) -> None:
    # 与投递逻辑对齐：仅 email 需要收件人；企微/钉钉走全局 webhook，无需 target
    channels = [c.strip() for c in (notify_method or "").split(",") if c.strip()]
    if "email" in channels and (not notify_target or not notify_target.strip()):
        raise HTTPException(status_code=400, detail="配置了邮件渠道时必须填写收件人")


def _get_plan_or_404(db: Session, plan_id: int) -> ReportPlan:
    plan = db.query(ReportPlan).filter(ReportPlan.id == plan_id).first()
    if not plan:
        raise HTTPException(status_code=404, detail="计划不存在")
    return plan


@router.get("", response_model=list[ReportPlanOut])
async def list_plans(
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """计划列表（按 id 倒序）。"""
    plans = db.query(ReportPlan).order_by(ReportPlan.id.desc()).all()
    return [_plan_out(db, p) for p in plans]


@router.get("/{plan_id}", response_model=ReportPlanOut)
async def get_plan(
    plan_id: int,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """计划详情（含模板名与跨计划引用提示）。"""
    return _plan_out(db, _get_plan_or_404(db, plan_id))


@router.post("", response_model=ReportPlanOut, status_code=201)
async def create_plan(
    data: ReportPlanCreate,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """创建计划。重名拒绝；模板 ID / 业务链必须存在（按巡检对象分支校验）。"""
    if db.query(ReportPlan).filter(ReportPlan.name == data.name).first():
        raise HTTPException(status_code=400, detail="计划名称已存在")
    if data.target_type == "chain":
        _validate_chain(db, data.chain_id)
    else:
        _validate_templates(db, data.template_ids)
    _validate_notify(db, data.notify_method, data.notify_target)
    # 评审 M2：跨零点调度预校验（monthly 1 号 + 跨零点不可调度，直接拒绝）
    from app.services import plan_service
    sched_err = plan_service.validate_plan_schedule(
        data.period_type, data.target_type, data.send_time,
        data.exec_lead_minutes, data.day_of_month)
    if sched_err:
        raise HTTPException(status_code=400, detail=sched_err)

    plan = ReportPlan(
        name=data.name, description=data.description,
        template_ids=data.template_ids if data.target_type == "templates" else [],
        target_type=data.target_type,
        chain_id=data.chain_id if data.target_type == "chain" else None,
        enabled=data.enabled,
        period_type=data.period_type, send_time=data.send_time,
        day_of_week=data.day_of_week, day_of_month=data.day_of_month,
        exec_lead_minutes=data.exec_lead_minutes,
        notify_method=data.notify_method, notify_target=data.notify_target,
    )
    db.add(plan)
    db.commit()
    db.refresh(plan)
    # P2 联动：自动编排执行任务（错峰 cron）+ 注册计划报告发送调度
    # （chain 计划无 per-template 执行任务，巡检由发送 job 内联触发）
    await plan_service.reschedule_plan(db, plan)
    plan_service.register_plan_send_job(plan)
    return _plan_out(db, plan)


@router.put("/{plan_id}", response_model=ReportPlanOut)
async def update_plan(
    plan_id: int,
    data: ReportPlanUpdate,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """更新计划（部分字段）。"""
    plan = _get_plan_or_404(db, plan_id)
    patch = data.model_dump(exclude_unset=True)

    if "name" in patch and patch["name"] != plan.name:
        if db.query(ReportPlan).filter(ReportPlan.name == patch["name"],
                                       ReportPlan.id != plan_id).first():
            raise HTTPException(status_code=400, detail="计划名称已存在")
    # 巡检对象切换：按合并后的 target_type 分支校验（chain 校验链存在，模板组校验模板存在）
    merged_target = patch.get("target_type", plan.target_type) or "templates"
    if merged_target == "chain":
        _validate_chain(db, patch.get("chain_id", plan.chain_id))
        if "target_type" in patch:
            patch["template_ids"] = []
    else:
        if "target_type" in patch:
            patch["chain_id"] = None
        tids = patch.get("template_ids", plan.template_ids) or []
        if not tids:
            raise HTTPException(status_code=400, detail="target_type=templates 时 template_ids 至少 1 个")
        if "template_ids" in patch:
            _validate_templates(db, patch["template_ids"])
    merged_method = patch.get("notify_method", plan.notify_method) or ""
    merged_target_notify = patch.get("notify_target", plan.notify_target) or ""
    _validate_notify(db, merged_method, merged_target_notify)
    # 评审 M2：按合并后生效配置预校验（含跨零点不可调度组合）
    from app.services import plan_service
    sched_err = plan_service.validate_plan_schedule(
        patch.get("period_type", plan.period_type), merged_target,
        patch.get("send_time", plan.send_time),
        patch.get("exec_lead_minutes", plan.exec_lead_minutes),
        patch.get("day_of_month", plan.day_of_month))
    if sched_err:
        raise HTTPException(status_code=400, detail=sched_err)

    for k, v in patch.items():
        setattr(plan, k, v)
    db.commit()
    db.refresh(plan)
    # P2 联动：模板/时间/开关变更 → 重排执行任务；发送调度同步替换或移除
    await plan_service.reschedule_plan(db, plan)
    if plan.enabled:
        plan_service.register_plan_send_job(plan)
    else:
        plan_service.unregister_plan_send_job(plan.id)
    return _plan_out(db, plan)


@router.delete("/{plan_id}")
async def delete_plan(
    plan_id: int,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """删除计划。已生成的计划报告（digest.plan_id）保留为历史。

    顺序必须「先摘离执行任务、后删计划行」：schedule_jobs.plan_id 外键无
    ondelete（NO ACTION），先删计划会在 DELETE 时直接外键冲突 500。
    """
    plan = _get_plan_or_404(db, plan_id)
    # P2 联动：先摘离（plan_id 置空并禁用作废任务、移出调度器）再删除计划行
    from app.services import plan_service
    await plan_service.unregister_plan_jobs(db, plan_id)
    plan_service.unregister_plan_send_job(plan_id)
    db.delete(plan)
    db.commit()
    return {"message": "已删除"}


@router.post("/{plan_id}/run")
async def run_plan_now(
    plan_id: int,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """立即生成并发送计划报告（手动触发，覆盖重建同业务日旧报告）。"""
    plan = _get_plan_or_404(db, plan_id)
    from app.services.plan_report_service import generate_plan_report
    digest = await generate_plan_report(db, plan, manual=True)
    return {
        "message": "已生成" if digest else "未生成",
        "digest_id": digest.id if digest else None,
        "status": digest.status if digest else "skipped",
        "sent_to": digest.notify_snapshot if digest else [],
    }