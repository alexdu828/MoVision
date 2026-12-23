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
from app.models.models import BizChain, InspectionTemplate, PlanGroup, ReportPlan
from app.routers.auth import get_current_user, require_role, TokenPayload
from app.services import plan_service
from app.schemas.report_plans import (PeriodConfig, ReportPlanCreate, ReportPlanUpdate,
                                      ReportPlanOut, check_periods_strict)

router = APIRouter()


def _plan_out(db: Session, plan: ReportPlan) -> dict:
    """组装输出：补模板名与跨计划引用提示（允许引用，仅提醒不互斥）；
    chain 计划模板列表恒为空，附带业务链名；周期归一输出（v1.11.0 多选）
    与所属分组名（未分组/组已不存在=None）。"""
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
        chain_name = chain.name if chain else "已删除业务链"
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
        "group_id": plan.group_id,
        "group_name": _group_name(db, plan.group_id),
        "periods": plan_service.normalize_periods(plan),
        "exec_lead_minutes": plan.exec_lead_minutes if plan.exec_lead_minutes is not None else 60,
        "notify_method": plan.notify_method or "",
        "notify_target": plan.notify_target or "",
        "wechat_webhook": "******" if plan.wechat_webhook else "",
        "dingtalk_webhook": "******" if plan.dingtalk_webhook else "",
        "attach_detail_excel": bool(
            True if plan.attach_detail_excel is None else plan.attach_detail_excel),
        "enabled": bool(plan.enabled),
        "created_at": plan.created_at,
        "updated_at": plan.updated_at,
        "template_names": [names.get(i, "已删除模板") for i in ids],
        "shared_templates": shared,
        "chain_name": chain_name,
    }


def _validate_templates(db: Session, template_ids: list[int]) -> None:
    found = {t.id for t in db.query(InspectionTemplate.id)
             .filter(InspectionTemplate.id.in_(template_ids)).all()}
    missing = [i for i in template_ids if i not in found]
    if missing:
        raise HTTPException(status_code=400, detail="所选巡检模板不存在或已删除")


def _validate_chain(db: Session, chain_id: int | None) -> None:
    """chain 计划校验：chain_id 必填且业务链存在。"""
    if not chain_id:
        raise HTTPException(status_code=400, detail="target_type=chain 时 chain_id 必填")
    if not db.query(BizChain.id).filter(BizChain.id == chain_id).first():
        raise HTTPException(status_code=400, detail="所选业务链不存在或已删除")


def _validate_notify(db: Session, notify_method: str, notify_target: str) -> None:
    # 与投递逻辑对齐：仅 email 需要收件人；企微/钉钉走全局 webhook，无需 target
    channels = [c.strip() for c in (notify_method or "").split(",") if c.strip()]
    if "email" in channels and (not notify_target or not notify_target.strip()):
        raise HTTPException(status_code=400, detail="配置了邮件渠道时必须填写收件人")


def _get_plan_or_404(db: Session, plan_id: int) -> ReportPlan:
    plan = db.query(ReportPlan).filter(ReportPlan.id == plan_id).first()
    if not plan:
        raise HTTPException(status_code=404, detail="任务不存在")
    return plan


def _validate_group(db: Session, group_id: int | None) -> None:
    """任务分组校验：未分组放行；分组必须存在（纯组织概念，不影响执行语义）。"""
    if not group_id:
        return
    if not db.query(PlanGroup.id).filter(PlanGroup.id == group_id).first():
        raise HTTPException(status_code=400, detail="所选任务分组不存在或已删除")


def _group_name(db: Session, group_id: int | None) -> str | None:
    """所属分组名；未分组=None。组行被外部直删（绕过 409 守卫）时同样回落 None，不 500。"""
    if not group_id:
        return None
    row = db.query(PlanGroup.name).filter(PlanGroup.id == group_id).first()
    return row.name if row else None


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
    """创建任务。重名拒绝；模板 ID / 业务链 / 任务分组必须存在（按巡检对象分支校验）。"""
    if db.query(ReportPlan).filter(ReportPlan.name == data.name).first():
        raise HTTPException(status_code=400, detail="任务名称已存在")
    if data.target_type == "chain":
        _validate_chain(db, data.chain_id)
    elif data.target_type == "templates":
        _validate_templates(db, data.template_ids)
    _validate_notify(db, data.notify_method, data.notify_target)
    _validate_group(db, data.group_id)
    # 评审 M2：跨零点调度预校验（monthly 1 号 + 跨零点不可调度，直接拒绝；
    # v1.11.0 对每个已选 monthly 周期逐一检查）
    sched_err = plan_service.validate_plan_schedule(
        [p.model_dump() for p in data.periods], data.target_type, data.exec_lead_minutes)
    if sched_err:
        raise HTTPException(status_code=400, detail=sched_err)

    plan = ReportPlan(
        name=data.name, description=data.description,
        template_ids=data.template_ids if data.target_type == "templates" else [],
        target_type=data.target_type,
        chain_id=data.chain_id if data.target_type == "chain" else None,
        group_id=data.group_id,
        enabled=data.enabled,
        periods=[p.model_dump() for p in data.periods],
        exec_lead_minutes=data.exec_lead_minutes,
        notify_method=data.notify_method, notify_target=data.notify_target,
        wechat_webhook=data.wechat_webhook,
        dingtalk_webhook=data.dingtalk_webhook,
        attach_detail_excel=data.attach_detail_excel,
    )
    db.add(plan)
    db.commit()
    db.refresh(plan)
    # P2 联动：自动编排执行任务（错峰 cron）+ 注册计划报告发送调度
    # （chain 计划无 per-template 执行任务，巡检由发送 job 内联触发）
    await plan_service.reschedule_plan(db, plan)
    plan_service.register_plan_send_job(plan)
    from app.services.audit_service import audit
    audit(db, "plan_create", user.sub, str(plan.id),
          f"name={plan.name} target={plan.target_type}", commit=True)
    return _plan_out(db, plan)


@router.put("/{plan_id}", response_model=ReportPlanOut)
async def update_plan(
    plan_id: int,
    data: ReportPlanUpdate,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """更新任务（部分字段）。periods 传入即整体替换；group_id 显式 null = 移出分组。"""
    plan = _get_plan_or_404(db, plan_id)
    patch = data.model_dump(exclude_unset=True)

    if "name" in patch and patch["name"] != plan.name:
        if db.query(ReportPlan).filter(ReportPlan.name == patch["name"],
                                       ReportPlan.id != plan_id).first():
            raise HTTPException(status_code=400, detail="任务名称已存在")
    # 巡检对象切换：按合并后的 target_type 分支校验（chain 校验链存在，模板组校验模板存在）
    merged_target = patch.get("target_type", plan.target_type) or "templates"
    if merged_target == "chain":
        _validate_chain(db, patch.get("chain_id", plan.chain_id))
        if "target_type" in patch:
            patch["template_ids"] = []
    elif merged_target == "all":
        if "target_type" in patch:
            patch["template_ids"] = []
            patch["chain_id"] = None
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
    for wk in ("wechat_webhook", "dingtalk_webhook"):
        if patch.get(wk) == "******":
            patch.pop(wk)
    # v1.11.0 周期整体替换：入参强校验（至少 1 个/类型去重/weekly、monthly 发送日）
    if "periods" in patch:
        try:
            check_periods_strict([PeriodConfig(**p) for p in (patch["periods"] or [])])
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
    if "group_id" in patch:
        _validate_group(db, patch["group_id"])
    # 评审 M2：按合并后生效配置预校验（含跨零点不可调度组合；逐 monthly 周期检查）
    sched_err = plan_service.validate_plan_schedule(
        patch.get("periods", plan.periods), merged_target,
        patch.get("exec_lead_minutes", plan.exec_lead_minutes))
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
    from app.services.audit_service import audit
    audit(db, "plan_update", user.sub, str(plan.id),
          f"name={plan.name} keys={','.join(sorted(patch))}", commit=True)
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
    plan_name = plan.name
    # P2 联动：先摘离（plan_id 置空并禁用作废任务、移出调度器）再删除计划行
    await plan_service.unregister_plan_jobs(db, plan_id)
    plan_service.unregister_plan_send_job(plan_id)
    db.delete(plan)
    db.commit()
    from app.services.audit_service import audit
    audit(db, "plan_delete", user.sub, str(plan_id), f"name={plan_name}", commit=True)
    return {"message": "已删除"}


@router.post("/{plan_id}/align-defaults")
async def align_plan_defaults(
    plan_id: int,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """旧计划时间对齐：仅把旧默认 18:30 发送时刻改为 08:00，保留其他自定义时间。"""
    plan = _get_plan_or_404(db, plan_id)
    periods = plan_service.normalize_periods(plan)
    changed = 0
    for p in periods:
        if str(p.get("send_time") or "") == "18:30":
            p["send_time"] = "08:00"
            changed += 1
    if changed:
        plan.periods = periods
        db.commit()
        db.refresh(plan)
        await plan_service.reschedule_plan(db, plan)
        if plan.enabled:
            plan_service.register_plan_send_job(plan)
    from app.services.audit_service import audit
    audit(db, "plan_align_defaults", user.sub, str(plan_id), f"changed={changed}", commit=True)
    return {"message": f"已对齐 {changed} 个周期发送时刻" if changed else "无需对齐",
            "changed": changed, "periods": plan_service.normalize_periods(plan)}


@router.post("/{plan_id}/collect")
async def collect_plan_now(
    plan_id: int,
    mode: str = "incremental",
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """立即采集（仅执行巡检落库，不生成/发送报告）。"""
    plan = _get_plan_or_404(db, plan_id)
    target = getattr(plan, "target_type", "templates") or "templates"
    if target == "chain":
        raise HTTPException(status_code=400, detail="业务链计划请使用立即生成")
    from app.services.scheduler_service import collect_templates
    tids = None if target == "all" else [
        t for t in (plan.template_ids or []) if isinstance(t, int)]
    if str(mode).lower() not in ("incremental", "full"):
        raise HTTPException(status_code=400, detail="mode 仅支持 incremental/full")
    try:
        task_ids = await collect_templates(db, tids, mode=str(mode).lower(),
                                           trigger_type="manual")
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"采集失败: {e}")
    from app.services.audit_service import audit
    audit(db, "plan_collect", user.sub, str(plan_id),
          f"name={plan.name} mode={mode} tasks={len(task_ids)}", commit=True)
    return {"message": f"采集完成，共 {len(task_ids)} 个任务", "task_ids": task_ids}


@router.post("/{plan_id}/run")
async def run_plan_now(
    plan_id: int,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """立即生成并发送任务报告（手动触发；v1.11.0 为每个已选周期各生成一份，
    覆盖重建同业务日同周期旧报告）。"""
    plan = _get_plan_or_404(db, plan_id)
    from app.services.plan_report_service import generate_plan_report
    digests = []
    for p in plan_service.normalize_periods(plan):
        digest = await generate_plan_report(db, plan, manual=True, period_type=p["type"])
        if digest:
            digests.append({"period_type": p["type"], "digest_id": digest.id,
                            "status": digest.status,
                            "sent_to": digest.notify_snapshot or []})
    from app.services.audit_service import audit
    audit(db, "plan_run", user.sub, str(plan_id), f"name={plan.name} generated={len(digests)}", commit=True)
    return {
        "message": f"已生成 {len(digests)} 份报告" if digests else "未生成",
        "digests": digests,
    }