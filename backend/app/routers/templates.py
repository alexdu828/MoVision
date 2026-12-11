"""巡检模板管理路由"""

from fastapi import APIRouter, Depends, HTTPException, Query
from app.routers.auth import require_role
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.models import InspectionTemplate
from app.schemas.schemas import (
    TemplateCreate, TemplateUpdate, TemplateOut,
    HostGroupOut, HostOut,
)
from app.routers.auth import get_current_user, get_zabbix_client, TokenPayload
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

    async with await get_zabbix_client(user) as client:
        host_svc = HostService(client)
        item_svc = ItemService(client)

        sample_host_id = host_id
        sample_host_name = ""
        if not sample_host_id:
            group_ids = [int(x) for x in host_group_ids.split(",") if x.strip()]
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

@router.get("", response_model=list[TemplateOut])
async def list_templates(
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """获取所有巡检模板"""
    from app.models.models import ScheduleJob
    templates = db.query(InspectionTemplate).order_by(InspectionTemplate.id.desc()).all()
    for t in templates:
        schedules = db.query(ScheduleJob).filter(ScheduleJob.template_id == t.id).all()
        t.schedule_names = [s.name for s in schedules]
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
    return template


@router.post("", response_model=TemplateOut, status_code=201)
async def create_template(
    data: TemplateCreate,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """创建巡检模板"""
    group_names = []
    host_names = []
    host_count = 0
    async with await get_zabbix_client(user) as client:
        svc = HostService(client)
        groups = await svc.get_groups()
        group_map = {int(g["groupid"]): g["name"] for g in groups}
        group_names = [group_map.get(gid, str(gid)) for gid in data.host_group_ids]

        if data.host_ids:
            hosts = await svc.get_hosts(data.host_ids)
            host_map = {int(h["hostid"]): h.get("name", h.get("host", "")) for h in hosts}
            host_names = [host_map.get(hid, str(hid)) for hid in data.host_ids]
            host_count = len(data.host_ids)
        elif data.host_group_ids:
            # 仅选主机组时回查组内实际主机数，避免 host_count 恒为 0
            hosts_in_groups = await svc.get_hosts_by_group(data.host_group_ids)
            host_count = len(hosts_in_groups)

    template = InspectionTemplate(
        name=data.name,
        description=data.description,
        host_group_ids=data.host_group_ids,
        host_group_names=group_names,
        host_ids=data.host_ids or None,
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
    if "host_group_ids" in update_data and update_data["host_group_ids"]:
        async with await get_zabbix_client(user) as client:
            svc = HostService(client)
            groups = await svc.get_groups()
            group_map = {int(g["groupid"]): g["name"] for g in groups}
            update_data["host_group_names"] = [
                group_map.get(gid, str(gid)) for gid in update_data["host_group_ids"]
            ]
    if "host_ids" in update_data and update_data["host_ids"]:
        async with await get_zabbix_client(user) as client:
            svc = HostService(client)
            hosts = await svc.get_hosts(update_data["host_ids"])
            host_map = {int(h["hostid"]): h.get("name", h.get("host", "")) for h in hosts}
            update_data["host_names"] = [host_map.get(hid, str(hid)) for hid in update_data["host_ids"]]
        update_data["host_count"] = len(update_data["host_ids"])
    elif "host_ids" in update_data and not update_data["host_ids"]:
        update_data["host_ids"] = None
        update_data["host_names"] = None
        update_data["host_count"] = 0
    if "checks" in update_data:
        update_data["checks"] = [c if isinstance(c, dict) else c for c in update_data["checks"]]

    for key, value in update_data.items():
        setattr(template, key, value)

    db.commit()
    db.refresh(template)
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
    # 检查是否被巡检计划关联
    from app.models.models import ScheduleJob, InspectionTask
    ref_count = db.query(ScheduleJob).filter(ScheduleJob.template_id == template_id).count()
    if ref_count > 0:
        raise HTTPException(status_code=400, detail=f"该模板被 {ref_count} 个巡检计划关联，请先解除关联后再删除")
    history_count = db.query(InspectionTask).filter(
        InspectionTask.template_id == template_id).count()
    db.delete(template)
    db.commit()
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

    # 自动生成不重名的新名称：原名称 - 副本 / 原名称 - 副本2 / ...
    base = src.name.strip()
    suffix = " - 副本"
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
    return new_tpl
