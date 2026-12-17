"""巡检模板管理路由"""

from fastapi import APIRouter, Depends, HTTPException, Query
from app.routers.auth import require_role
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.models import (
    InspectionTemplate, InspectionTask, ScheduleJob, ReportPlan, BizNode,
)
from app.schemas.schemas import (
    TemplateCreate, TemplateUpdate, TemplateOut,
    HostGroupOut, HostOut,
)
from app.routers.auth import get_current_user, get_zabbix_client, TokenPayload
from app.services.audit_service import audit
from app.zabbix.client import HostService, ItemService

router = APIRouter()


@router.get("/host-groups", response_model=list[HostGroupOut])
async def list_host_groups(
    user: TokenPayload = Depends(get_current_user),
):
    """获取 Zabbix 主机组列表"""
    async with await get_zabbix_client(user) as client:
        svc = HostService(client)
        groups = await svc.get_groups()
    return [HostGroupOut(groupid=g["groupid"], name=g["name"]) for g in groups]


@router.get("/hosts", response_model=list[HostOut])
async def list_hosts(
    group_ids: str = "",
    user: TokenPayload = Depends(get_current_user),
):
    """获取主机列表，可选按主机组过滤"""
    async with await get_zabbix_client(user) as client:
        svc = HostService(client)
        if group_ids:
            ids = [int(x) for x in group_ids.split(",") if x.strip()]
            hosts = await svc.get_hosts_by_group(ids)
        else:
            hosts = await svc.get_hosts()
    return [
        HostOut(
            hostid=h["hostid"],
            host=h["host"],
            name=h["name"],
            status=h["status"],
            groups=[HostGroupOut(groupid=g["groupid"], name=g["name"]) for g in h.get("groups", [])],
        )
        for h in hosts
    ]


# 检查类型 → 搜索 pattern（用于从 Zabbix 自动检测 Key）
# 使用较宽的搜索词以覆盖不同场景（标准 Linux / VMware / 自定义模板）
CHECK_KEY_PATTERNS = {
    "cpu_usage": "cpu",
    "cpu_load": "cpu.load",
    "memory_usage": "memory",
    "memory_available": "memory",
    "disk_usage": "fs.size",
    "disk_io": "dev.read",
    "network_in": "net.if.in",
    "network_out": "net.if.out",
    "system_uptime": "uptime",
    "ping_loss": "icmpping",
    "ping_response": "icmpping",
    "port_check": "net.tcp",
    "service_status": "service.state",
    "ssl_expiry": "ssl.cert",
    "log_error_count": "log",
}


@router.get("/suggest-keys")
async def suggest_item_keys(
    host_group_ids: str = Query(..., description="主机组ID，逗号分隔"),
    check_type: str = Query(..., description="检查类型"),
    search: str = Query("", description="额外搜索关键词"),
    user: TokenPayload = Depends(get_current_user),
):
    """根据主机组和检查类型，从 Zabbix 自动检测真实存在的监控项 Key

    返回按 key_ 去重后的候选列表，供前端用户选择。
    """
    group_ids = [int(x) for x in host_group_ids.split(",") if x.strip()]
    if not group_ids:
        return {"items": []}

    # 确定搜索 pattern
    pattern = search or CHECK_KEY_PATTERNS.get(check_type, "")
    if not pattern:
        return {"items": []}

    async with await get_zabbix_client(user) as client:
        host_svc = HostService(client)
        item_svc = ItemService(client)

        hosts = await host_svc.get_hosts_by_group(group_ids)
        if not hosts:
            return {"items": []}

        host_ids = [int(h["hostid"]) for h in hosts]
        host_map = {int(h["hostid"]): h.get("name", h.get("host", "")) for h in hosts}

        all_items = await item_svc.search_by_key(host_ids, pattern)

    # 按 key_ 去重
    seen = set()
    unique = []
    for item in all_items:
        key = item.get("key_", "")
        if key not in seen:
            seen.add(key)
            unique.append({
                "itemid": item["itemid"],
                "hostid": item["hostid"],
                "name": item.get("name", ""),
                "key_": key,
                "value_type": item.get("value_type", "0"),
                "units": item.get("units", ""),
                "host_name": host_map.get(int(item["hostid"]), ""),
            })

    return {"items": unique}


@router.get("/preview-match")
async def preview_item_match(
    check_type: str = Query(..., description="检查类型"),
    item_key: str = Query("", description="监控项键值输入（精确/关键字/通配符/留空）"),
    host_id: int = Query(0, description="样例主机ID（0 则取主机组第一台）"),
    host_group_ids: str = Query("", description="主机组ID，逗号分隔（host_id 为 0 时用）"),
    user: TokenPayload = Depends(get_current_user),
):
    """预览匹配：在样例主机上实时演算 item_key 输入会命中哪些监控项

    与巡检执行使用同一套匹配逻辑（app.services.item_matcher），
    支持精确 key / 关键字模糊 / 通配符 / 留空自动发现四种模式。
    """
    from app.services.inspector import CHECK_ITEM_MAP, CHECK_ITEM_FALLBACK
    from app.services.item_matcher import resolve_matches, normalize_value

    group_ids = [int(x) for x in host_group_ids.split(",") if x.strip()] if host_group_ids else []
    async with await get_zabbix_client(user) as client:
        host_svc = HostService(client)
        item_svc = ItemService(client)

        sample_host_id = host_id
        sample_host_name = ""
        if sample_host_id:
            # 指定样例主机时必须仍属于当前模板所选主机组，防止预览结果误导
            hosts = await host_svc.get_hosts([sample_host_id], group_ids=group_ids or None)
            if not hosts:
                detail = "样例主机不属于所选主机组" if group_ids else "样例主机不存在"
                raise HTTPException(status_code=400, detail=detail)
            sample_host_name = hosts[0].get("name", hosts[0].get("host", ""))
        else:
            if not group_ids:
                raise HTTPException(status_code=400, detail="请指定样例主机或主机组")
            hosts = await host_svc.get_hosts_by_group(group_ids)
            if not hosts:
                return {"mode": "", "host_name": "", "items": []}
            sample_host_id = int(hosts[0]["hostid"])
            sample_host_name = hosts[0].get("name", hosts[0].get("host", ""))

        items = await item_svc.get_by_host(sample_host_id)

    default_keys = [CHECK_ITEM_MAP.get(check_type, "")] + CHECK_ITEM_FALLBACK.get(check_type, [])
    default_keys = [k for k in default_keys if k]
    mode, matches = resolve_matches(check_type, item_key, items, default_keys)

    out = []
    for m in matches:
        item = m["item"]
        raw = item.get("lastvalue", "")
        try:
            norm = normalize_value(check_type, m.get("mode", ""), float(raw))
        except (TypeError, ValueError):
            norm = None
        out.append({
            "itemid": item.get("itemid"),
            "key_": item.get("key_", ""),
            "name": item.get("name", ""),
            "units": item.get("units", ""),
            "lastvalue": raw,
            "instance": m.get("instance", ""),
            "mode": m.get("mode", ""),
            "normalized_value": norm,
        })
    return {"mode": mode, "host_id": sample_host_id, "host_name": sample_host_name, "items": out}


# ─── 模板 CRUD ─────────────────────────────────────────

def _populate_schedule_names(db: Session, templates: list[InspectionTemplate]) -> None:
    """批量填充 schedule_names：一次查 ScheduleJob + ReportPlan，跳过已从计划移除的失效任务。"""
    if not templates:
        return
    ids = [t.id for t in templates]
    jobs = db.query(ScheduleJob).filter(ScheduleJob.template_id.in_(ids)).all()
    plan_ids = {j.plan_id for j in jobs if j.plan_id is not None}
    plans = {}
    if plan_ids:
        plans = {p.id: p for p in db.query(ReportPlan).filter(ReportPlan.id.in_(plan_ids)).all()}
    names: dict[int, list[str]] = {}
    for j in jobs:
        if j.plan_id is not None:
            plan = plans.get(j.plan_id)
            if plan is None or (plan.target_type or "templates") != "templates":
                continue
            if j.template_id not in (plan.template_ids or []):
                continue  # 计划已移除该模板，残留禁用任务不再展示
        names.setdefault(j.template_id, []).append(j.name)
    for t in templates:
        t.schedule_names = names.get(t.id, [])


def _ensure_unique_name(db: Session, name: str, exclude_id: int | None = None) -> None:
    q = db.query(InspectionTemplate.id).filter(InspectionTemplate.name == name)
    if exclude_id is not None:
        q = q.filter(InspectionTemplate.id != exclude_id)
    if q.first() is not None:
        raise HTTPException(status_code=400, detail=f"模板名称「{name}」已存在")


@router.get("", response_model=list[TemplateOut])
async def list_templates(
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """获取所有巡检模板"""
    templates = db.query(InspectionTemplate).order_by(InspectionTemplate.id.desc()).all()
    _populate_schedule_names(db, templates)
    return templates


@router.get("/{template_id}", response_model=TemplateOut)
async def get_template(
    template_id: int,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """获取单个模板详情"""
    template = db.query(InspectionTemplate).filter(InspectionTemplate.id == template_id).first()
    if not template:
        raise HTTPException(status_code=404, detail="模板不存在")
    _populate_schedule_names(db, [template])
    return template


@router.post("", response_model=TemplateOut, status_code=201)
async def create_template(
    data: TemplateCreate,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """创建巡检模板"""
    _ensure_unique_name(db, data.name)
    group_ids = list(dict.fromkeys(data.host_group_ids))
    host_ids = list(dict.fromkeys(data.host_ids))
    async with await get_zabbix_client(user) as client:
        svc = HostService(client)
        groups = await svc.get_groups()
        group_map = {int(g["groupid"]): g["name"] for g in groups}
        missing_groups = [gid for gid in group_ids if gid not in group_map]
        if missing_groups:
            raise HTTPException(status_code=400, detail=f"主机组不存在: {','.join(map(str, missing_groups))}")
        group_names = [group_map[gid] for gid in group_ids]

        host_names = []
        host_count = 0
        if host_ids:
            hosts = await svc.get_hosts(host_ids, group_ids=group_ids)
            host_map = {int(h["hostid"]): h.get("name", h.get("host", "")) for h in hosts}
            missing_hosts = [hid for hid in host_ids if hid not in host_map]
            if missing_hosts:
                raise HTTPException(
                    status_code=400,
                    detail=f"以下主机不存在或不属于所选主机组: {','.join(map(str, missing_hosts))}",
                )
            host_names = [host_map[hid] for hid in host_ids]
            host_count = len(host_ids)
        else:
            # 仅选主机组（host_ids 为空=全组）时回查组内实际主机数，避免 host_count 恒为 0
            hosts_in_groups = await svc.get_hosts_by_group(group_ids)
            host_count = len(hosts_in_groups)

    template = InspectionTemplate(
        name=data.name,
        business_group=data.business_group,
        description=data.description,
        host_group_ids=group_ids,
        host_group_names=group_names,
        host_ids=host_ids or None,
        host_names=host_names or None,
        host_count=host_count,
        checks=[c.model_dump() for c in data.checks],
        weight_config=data.weight_config.model_dump() if data.weight_config else None,
        enabled=data.enabled,
        created_by=user.sub,
    )
    db.add(template)
    db.commit()
    db.refresh(template)
    audit(db, "template_create", user.sub, str(template.id), f"name={template.name}", commit=True)
    return template


@router.put("/{template_id}", response_model=TemplateOut)
async def update_template(
    template_id: int,
    data: TemplateUpdate,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """更新巡检模板"""
    template = db.query(InspectionTemplate).filter(InspectionTemplate.id == template_id).first()
    if not template:
        raise HTTPException(status_code=404, detail="模板不存在")

    update_data = data.model_dump(exclude_unset=True)
    if "name" in update_data:
        _ensure_unique_name(db, update_data["name"], exclude_id=template_id)
    for list_key in ("host_group_ids", "host_ids"):
        if list_key in update_data and update_data[list_key] is not None:
            update_data[list_key] = list(dict.fromkeys(update_data[list_key]))

    if "host_group_ids" in update_data or "host_ids" in update_data:
        effective_group_ids = update_data.get("host_group_ids", template.host_group_ids) or []
        if not effective_group_ids:
            raise HTTPException(status_code=400, detail="至少选择一个目标主机组")
        async with await get_zabbix_client(user) as client:
            svc = HostService(client)
            if "host_group_ids" in update_data:
                groups = await svc.get_groups()
                group_map = {int(g["groupid"]): g["name"] for g in groups}
                missing_groups = [gid for gid in effective_group_ids if gid not in group_map]
                if missing_groups:
                    raise HTTPException(status_code=400, detail=f"主机组不存在: {','.join(map(str, missing_groups))}")
                update_data["host_group_names"] = [group_map[gid] for gid in effective_group_ids]
                group_hosts = await svc.get_hosts_by_group(effective_group_ids)
                group_host_map = {int(h["hostid"]): h.get("name", h.get("host", "")) for h in group_hosts}
                if "host_ids" not in update_data:
                    # 仅改主机组：保留仍属于新组的主机；无交集则回落全组语义
                    old_ids = [int(x) for x in (template.host_ids or [])]
                    kept = [hid for hid in old_ids if hid in group_host_map]
                    if kept:
                        update_data["host_ids"] = kept
                        update_data["host_names"] = [group_host_map[hid] for hid in kept]
                        update_data["host_count"] = len(kept)
                    else:
                        update_data["host_ids"] = None
                        update_data["host_names"] = None
                        update_data["host_count"] = len(group_host_map)
                else:
                    explicit = update_data["host_ids"] or []
                    if explicit:
                        missing_hosts = [hid for hid in explicit if hid not in group_host_map]
                        if missing_hosts:
                            raise HTTPException(
                                status_code=400,
                                detail=f"以下主机不存在或不属于所选主机组: {','.join(map(str, missing_hosts))}",
                            )
                        update_data["host_ids"] = explicit
                        update_data["host_names"] = [group_host_map[hid] for hid in explicit]
                        update_data["host_count"] = len(explicit)
                    else:
                        update_data["host_ids"] = None
                        update_data["host_names"] = None
                        update_data["host_count"] = len(group_host_map)
            else:
                explicit = update_data["host_ids"] or []
                if explicit:
                    hosts = await svc.get_hosts(explicit, group_ids=effective_group_ids)
                    host_map = {int(h["hostid"]): h.get("name", h.get("host", "")) for h in hosts}
                    missing_hosts = [hid for hid in explicit if hid not in host_map]
                    if missing_hosts:
                        raise HTTPException(
                            status_code=400,
                            detail=f"以下主机不存在或不属于所选主机组: {','.join(map(str, missing_hosts))}",
                        )
                    update_data["host_ids"] = explicit
                    update_data["host_names"] = [host_map[hid] for hid in explicit]
                    update_data["host_count"] = len(explicit)
                else:
                    group_hosts = await svc.get_hosts_by_group(effective_group_ids)
                    update_data["host_ids"] = None
                    update_data["host_names"] = None
                    update_data["host_count"] = len(group_hosts)

    for key, value in update_data.items():
        setattr(template, key, value)

    db.commit()
    db.refresh(template)
    changed = ",".join(sorted(data.model_fields_set))
    audit(db, "template_update", user.sub, str(template.id), f"name={template.name} keys={changed}", commit=True)
    return template


@router.delete("/{template_id}")
async def delete_template(
    template_id: int,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """删除巡检模板（历史任务保留：template_id 置 NULL，依赖 template_name 快照，迁移 0016）"""
    template = db.query(InspectionTemplate).filter(InspectionTemplate.id == template_id).first()
    if not template:
        raise HTTPException(status_code=404, detail="模板不存在")
    template_name = template.name
    # 真实引用：汇总计划（template_ids）、业务链设备节点、启用中的调度任务
    plans = [
        p for p in db.query(ReportPlan).all()
        if template_id in (p.template_ids or [])
    ]
    if plans:
        raise HTTPException(
            status_code=400,
            detail=f"该模板被 {len(plans)} 个巡检计划关联（{plans[0].name}），请先解除关联后再删除",
        )
    nodes = [n for n in db.query(BizNode).all() if template_id in (n.template_ids or [])]
    if nodes:
        raise HTTPException(
            status_code=400,
            detail=f"该模板被 {len(nodes)} 个业务链节点引用（{nodes[0].name}），请先解除关联后再删除",
        )
    jobs = db.query(ScheduleJob).filter(ScheduleJob.template_id == template_id).all()
    active_jobs = [j for j in jobs if j.enabled]
    if active_jobs:
        raise HTTPException(
            status_code=400,
            detail=f"该模板被 {len(active_jobs)} 个启用中的调度任务引用，请先停用或删除后再删除",
        )
    # 已禁用/计划移除后的历史任务仅摘除模板引用，保留任务行与历史任务快照
    for job in jobs:
        job.template_id = None
    if jobs:
        db.flush()
    history_count = db.query(InspectionTask).filter(
        InspectionTask.template_id == template_id).count()
    db.delete(template)
    db.commit()
    audit(db, "template_delete", user.sub, str(template_id),
          f"name={template_name} history={history_count} detached_jobs={len(jobs)}", commit=True)
    if history_count:
        return {"message": f"已删除。历史 {history_count} 条巡检任务已保留（不再关联该模板）"}
    return {"message": "已删除"}


@router.post("/{template_id}/copy", response_model=TemplateOut, status_code=201)
async def copy_template(
    template_id: int,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """复制巡检模板（创建副本，名称追加 ' - 副本'）"""
    src = db.query(InspectionTemplate).filter(InspectionTemplate.id == template_id).first()
    if not src:
        raise HTTPException(status_code=404, detail="模板不存在")

    # 自动生成不重名的新名称：原名称 - 副本 / 原名称 - 副本2 / ...（总长不超过列宽 200）
    suffix = " - 副本"
    base = src.name.strip()[:200 - len(suffix) - 4]
    new_name = base + suffix
    existing_names: set[str] = {
        row[0] for row in db.query(InspectionTemplate.name).all()
    }
    if new_name in existing_names:
        idx = 2
        while f"{base}{suffix}{idx}" in existing_names:
            idx += 1
        new_name = f"{base}{suffix}{idx}"

    new_tpl = InspectionTemplate(
        name=new_name,
        business_group=src.business_group,
        description=src.description,
        host_group_ids=src.host_group_ids,
        host_group_names=src.host_group_names,
        host_ids=src.host_ids,
        host_names=src.host_names,
        host_count=src.host_count,
        checks=src.checks,
        weight_config=src.weight_config,
        enabled=False,  # 副本默认禁用，避免误触发
        created_by=user.sub,
    )
    db.add(new_tpl)
    db.commit()
    db.refresh(new_tpl)
    audit(db, "template_copy", user.sub, str(new_tpl.id),
          f"source={template_id} name={new_tpl.name}", commit=True)
    return new_tpl
