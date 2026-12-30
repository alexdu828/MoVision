"""业务链巡检执行服务（业务视图）。

沿业务链节点编排一次巡检，结果归属节点（InspectionResult.node_id）：
- 所有节点统一按「绑定主机 + 节点监控项」拉取 Zabbix 监控项当前值，落指标明细；
- 指标判级来自节点所选健康触发器的实时状态（多个触发器取最严重）；
- 未被任何所选指标覆盖的触发器单独落一条检查结果，保证节点健康变化可追溯。

单节点失败隔离，不拖垮整链；任务汇总分与业务链统一口径（节点加权平均）。
Zabbix 凭据不可达时任务落 FAILED（保留首因）。
"""

import logging
from datetime import datetime

from sqlalchemy.orm import Session

from app.models.models import (
    BizChain, BizEdge, BizNode, InspectionResult, InspectionTask, Severity, TaskStatus,
)
from app.routers.auth import get_zabbix_client
from app.services.biz_group import (
    group_trigger_item_keys,
    group_trigger_token,
    group_worst,
    is_group_node,
    normalize_item_keys,
)
from app.services.biz_propagation import SEV_RANK
from app.services.chain_state import (
    build_signals,
    compute_states,
    fetch_live_trigger_signals_detailed,
)
from app.zabbix.client import HostService, ItemService, ZabbixClient

logger = logging.getLogger(__name__)

_TRIGGER_STATUS_TEXT = {
    "healthy": "正常",
    "warning": "警告",
    "error": "一般严重",
    "critical": "严重",
    "unknown": "未知",
}


def _worst_severity(values: list[str]) -> str:
    return group_worst(values)


async def _live_trigger_signals(client: ZabbixClient, nodes: list[BizNode]) -> dict[int, dict[str, str]]:
    """节点所选触发器的 Zabbix 实时状态（与业务画布共用同一实现）。

    采集失败不再静默吞掉：任务需落 FAILED，而不是 COMPLETED 且全量 unknown。
    """
    signals, errors = await fetch_live_trigger_signals_detailed(client, nodes)
    if errors:
        raise RuntimeError("；".join(errors))
    return signals


async def _run_group_node(node: BizNode, host_svc: HostService, item_svc: ItemService,
                          task: InspectionTask, live_node: dict,
                          host_cache: dict[int, dict]) -> list[InspectionResult]:
    """群组节点执行：展开群组内每台主机，逐主机按 key_/触发器签名落检查结果。"""
    if node.host_group_id is None:
        return []
    metrics = [m for m in (node.metrics or []) if isinstance(m, dict)]
    triggers = [t for t in (node.triggers or []) if isinstance(t, dict)]
    if not metrics and not triggers:
        return []

    hosts = await host_svc.get_hosts_by_group([int(node.host_group_id)])
    if not hosts:
        return []

    keys: list[str] = []
    for m in metrics:
        key = str(m.get("key_") or "").strip()
        if key and key not in keys:
            keys.append(key)

    tokens = [group_trigger_token(t) for t in triggers]
    live_hosts = live_node.get("hosts") if isinstance(live_node, dict) else None
    if not isinstance(live_hosts, dict):
        live_hosts = {}

    out: list[InspectionResult] = []
    for host in hosts:
        if str(host.get("status")) == "1":
            continue
        try:
            host_id = int(host.get("hostid"))
        except (TypeError, ValueError):
            continue
        host_name = str(host.get("name") or host.get("host") or host_id)
        host_cache[host_id] = host
        host_live = (live_hosts.get(str(host_id)) or {}).get("triggers") or {}
        if not isinstance(host_live, dict):
            host_live = {}

        by_key: dict[str, dict] = {}
        if keys:
            try:
                items = await item_svc.get_by_keys(host_id, keys)
                by_key = {str(it.get("key_") or ""): it for it in (items or [])}
            except Exception as e:
                logger.warning(f"[biz] 群组节点 {node.name} 主机 {host_name}({host_id}) 监控项拉取失败: {e}")

        covered_tokens: set[str] = set()
        for m in metrics:
            key = str(m.get("key_") or "").strip()
            if not key:
                continue
            zitem = by_key.get(key) or {}
            iid = str(zitem.get("itemid") or "").strip()
            matching: list[str] = []
            for t, token in zip(triggers, tokens):
                if key in group_trigger_item_keys(t):
                    matching.append(token)
            if matching:
                covered_tokens.update(matching)
            if zitem:
                if matching:
                    sevs = [host_live.get(token, "unknown") for token in matching]
                    severity = group_worst(sevs)
                else:
                    severity = "unknown"
            else:
                severity = "unknown"
            out.append(InspectionResult(
                task_id=task.id,
                node_id=node.id,
                host_id=host_id,
                host_name=host_name,
                check_type="zabbix_item",
                check_name=str(m.get("name") or key),
                item_key=key,
                item_id=int(iid) if iid.isdigit() else None,
                current_value=zitem.get("lastvalue") or "N/A",
                unit=str(zitem.get("units") or m.get("unit") or ""),
                severity=Severity(severity),
            ))

        for t, token in zip(triggers, tokens):
            if token in covered_tokens:
                continue
            severity = host_live.get(token, "unknown")
            if severity not in SEV_RANK:
                severity = "unknown"
            out.append(InspectionResult(
                task_id=task.id,
                node_id=node.id,
                host_id=host_id,
                host_name=host_name,
                check_type="zabbix_trigger",
                check_name=str(t.get("description") or "未命名触发器"),
                item_key="",
                item_id=None,
                current_value=_TRIGGER_STATUS_TEXT.get(severity, "未知"),
                unit="",
                severity=Severity(severity),
            ))
    return out


async def _run_node(node: BizNode, host_svc: HostService, item_svc: ItemService,
                    task: InspectionTask, live_node: dict,
                    host_cache: dict[int, dict]) -> list[InspectionResult]:
    """统一节点执行：监控项明细 + 触发器健康状态判级。"""
    if is_group_node(node):
        return await _run_group_node(node, host_svc, item_svc, task, live_node, host_cache)
    if node.host_id is None:
        return []
    metrics = [m for m in (node.metrics or []) if isinstance(m, dict)]
    triggers = [t for t in (node.triggers or []) if isinstance(t, dict)]
    if not metrics and not triggers:
        return []

    host = host_cache.get(node.host_id)
    if host is None:
        hosts = await host_svc.get_hosts(host_ids=[node.host_id])
        if not hosts:
            raise RuntimeError("节点绑定的主机不存在")
        host = hosts[0]
        host_cache[node.host_id] = host
    host_name = node.host_name or host.get("name") or host.get("host") or node.name

    keys = []
    for m in metrics:
        key = str(m.get("key_") or "").strip()
        if key and key not in keys:
            keys.append(key)
    items = await item_svc.get_by_keys(node.host_id, keys) if keys else []
    by_key = {str(it.get("key_") or ""): it for it in items}

    out: list[InspectionResult] = []
    covered_trigger_ids: set[str] = set()
    trigger_keys = {
        str(t.get("triggerid") or "").strip(): set(normalize_item_keys(t.get("item_keys")))
        for t in triggers
    }
    for m in metrics:
        key = str(m.get("key_") or "").strip()
        if not key:
            continue
        zitem = by_key.get(key) or {}
        iid = str(zitem.get("itemid") or m.get("itemid") or "").strip()
        severities: list[str] = []
        for t in triggers:
            tid = str(t.get("triggerid") or "").strip()
            if not tid:
                continue
            raw_ids = t.get("itemids") or []
            if isinstance(raw_ids, str):
                raw_ids = [raw_ids]
            t_itemids = {str(x).strip() for x in raw_ids if str(x).strip()}
            if (iid and iid in t_itemids) or key in trigger_keys.get(tid, set()):
                covered_trigger_ids.add(tid)
                severities.append(live_node.get(tid, "unknown"))
        severity = _worst_severity(severities)
        out.append(InspectionResult(
            task_id=task.id,
            node_id=node.id,
            host_id=node.host_id,
            host_name=host_name,
            check_type="zabbix_item",
            check_name=str(m.get("name") or key),
            item_key=key,
            item_id=int(iid) if iid.isdigit() else None,
            current_value=zitem.get("lastvalue") or "N/A",
            unit=str(zitem.get("units") or m.get("unit") or ""),
            severity=Severity(severity),
        ))

    for t in triggers:
        tid = str(t.get("triggerid") or "").strip()
        if not tid or tid in covered_trigger_ids:
            continue
        severity = live_node.get(tid, "unknown")
        if severity not in SEV_RANK:
            severity = "unknown"
        out.append(InspectionResult(
            task_id=task.id,
            node_id=node.id,
            host_id=node.host_id,
            host_name=host_name,
            check_type="zabbix_trigger",
            check_name=str(t.get("description") or "未命名触发器"),
            item_key="",
            item_id=None,
            current_value=_TRIGGER_STATUS_TEXT.get(severity, "未知"),
            unit="",
            severity=Severity(severity),
        ))
    return out


async def _alert_biz_failure(plan_id, chain, task) -> None:
    """M4：业务链计划巡检失败时按计划渠道发出执行失败提醒。"""
    if not plan_id:
        return
    try:
        from app.services.scheduler_service import notify_plan_failure
        await notify_plan_failure(
            plan_id, f"业务链巡检({chain.name})",
            task.error_message or "业务链巡检执行失败")
    except Exception as e:
        logger.warning(f"[biz] 业务链失败提醒发送异常: {e}")


async def run_business_inspection(db: Session, chain: BizChain,
                                  trigger_type: str = "manual",
                                  schedule_job_id: int | None = None,
                                  plan_id: int | None = None) -> InspectionTask:
    """执行业务链巡检：单任务（scope=business）汇总全链节点结果。"""
    task = InspectionTask(
        template_id=None,
        template_name=chain.name,
        scope="business",
        chain_id=chain.id,
        plan_id=plan_id,
        status=TaskStatus.RUNNING,
        trigger_type=trigger_type,
        schedule_job_id=schedule_job_id,
        started_at=datetime.now(),
    )
    db.add(task)
    db.commit()
    db.refresh(task)

    nodes = db.query(BizNode).filter(BizNode.chain_id == chain.id).order_by(BizNode.id).all()
    try:
        zx = await get_zabbix_client()
    except Exception as e:
        task.status = TaskStatus.FAILED
        task.error_message = f"Zabbix 凭据解析失败: {e}"
        task.finished_at = datetime.now()
        task.duration_seconds = (task.finished_at - task.started_at).total_seconds()
        db.commit()
        db.refresh(task)
        await _alert_biz_failure(plan_id, chain, task)
        return task

    results: list[InspectionResult] = []
    try:
        async with ZabbixClient(url=zx.url, timeout=zx.timeout, verify=zx.verify) as client:
            client._auth_token = zx._auth_token
            host_svc = HostService(client)
            item_svc = ItemService(client)
            latest = await _live_trigger_signals(client, nodes)
            host_cache: dict[int, dict] = {}
            for node in nodes:
                try:
                    rs = await _run_node(node, host_svc, item_svc, task,
                                         latest.get(node.id, {}), host_cache)
                    results.extend(rs)
                except Exception as e:
                    logger.warning(f"[biz] 节点 {node.name}({node.id}) 巡检失败（已隔离）: {e}")
    except Exception as e:
        logger.exception("业务巡检执行失败")
        task.status = TaskStatus.FAILED
        task.error_message = (str(e).strip() or type(e).__name__)[:2000]
        task.finished_at = datetime.now()
        task.duration_seconds = (task.finished_at - task.started_at).total_seconds()
        db.commit()
        db.refresh(task)
        await _alert_biz_failure(plan_id, chain, task)
        return task

    for r in results:
        db.add(r)
    if results:
        by_node: dict[int, list[InspectionResult]] = {}
        for r in results:
            if r.node_id is not None:
                by_node.setdefault(r.node_id, []).append(r)
        edges = db.query(BizEdge).filter(BizEdge.chain_id == chain.id).all()
        edge_dicts = [
            {"source_id": e.source_id, "target_id": e.target_id,
             "strength": e.strength, "item_links": e.item_links or []}
            for e in edges
        ]
        signals = build_signals(nodes, node_results_by_node=by_node)
        status, _ = compute_states(
            nodes, edge_dicts, signals, chain.root_node_ids or [])
        sev_names = [
            (r.severity.value if isinstance(r.severity, Severity) else str(r.severity))
            for r in results
        ]
        task.total_hosts = len({r.host_id for r in results})
        task.total_checks = len(results)
        task.healthy_count = sev_names.count("healthy")
        task.warning_count = sev_names.count("warning")
        task.error_count = sev_names.count("error")
        task.critical_count = sev_names.count("critical")
        task.overall_score = status.get("score")
    else:
        # 无数据语义：不按 0 分收尾，overall_score=None 不参与均分
        task.total_hosts = 0
        task.total_checks = 0
        task.healthy_count = 0
        task.warning_count = 0
        task.error_count = 0
        task.critical_count = 0
        task.overall_score = None
    task.status = TaskStatus.COMPLETED
    task.finished_at = datetime.now()
    task.duration_seconds = (task.finished_at - task.started_at).total_seconds()
    db.commit()
    db.refresh(task)
    return task
