"""业务链巡检执行服务（P2 业务巡检）。

沿业务链节点编排一次巡检，结果归属节点（InspectionResult.node_id）：
- 设备节点：按绑定 template_ids 逐模板复用 InspectionEngine 单主机检查逻辑
  （_check_single_host），主机限定为节点绑定的 host_id；
- 应用节点：按 app_items 取 Zabbix 实时状态——lastvalue 作展示值，
  关联触发器的当前问题 severity 作判级（无触发器覆盖 = unknown）。

单节点/单模板失败隔离，不拖垮整链；任务汇总统计与设备巡检同口径
（HealthScorer）。Zabbix 凭据不可达时任务落 FAILED（保留首因）。
"""

import logging
from datetime import datetime

from sqlalchemy.orm import Session

from app.models.models import (
    BizChain, BizNode, InspectionResult, InspectionTask,
    InspectionTemplate, Severity, TaskStatus,
)
from app.routers.auth import get_zabbix_client
from app.services.health_scorer import HealthScorer
from app.services.inspector import InspectionEngine
from app.zabbix.client import HostService, ItemService, HistoryService, ZabbixClient

logger = logging.getLogger(__name__)

# Zabbix trigger severity → 本系统 severity 及实时信号采集统一由 chain_state 提供
async def _live_app_signals(client: ZabbixClient, nodes: list[BizNode]) -> dict[int, dict[str, str]]:
    """应用节点监控项的 Zabbix 实时触发器状态（与业务画布共用同一实现）。"""
    from app.services.chain_state import fetch_live_app_signals
    try:
        return await fetch_live_app_signals(client, nodes)
    except Exception as e:
        logger.warning(f"[biz] 应用节点实时信号采集失败（已降级 unknown）: {e}")
        return {}


async def _run_device_node(node: BizNode, templates: dict[int, InspectionTemplate],
                           engine: InspectionEngine, client: ZabbixClient,
                           host_svc: HostService, item_svc: ItemService,
                           history_svc: HistoryService, task: InspectionTask,
                           host_cache: dict[int, dict]) -> list[InspectionResult]:
    """设备节点：绑定主机 × 逐模板执行现有单主机检查逻辑，结果补 node_id。"""
    if node.host_id is None or not node.template_ids:
        return []
    host = host_cache.get(node.host_id)
    if host is None:
        hosts = await host_svc.get_hosts(host_ids=[node.host_id])
        if not hosts:
            raise RuntimeError(f"主机 {node.host_id} 不存在")
        host = hosts[0]
        host_cache[node.host_id] = host
    out: list[InspectionResult] = []
    for tid in node.template_ids:
        tpl = templates.get(tid)
        if tpl is None:
            logger.warning(f"[biz] 节点 {node.name}({node.id}) 模板 {tid} 不存在或已禁用（跳过）")
            continue
        try:
            rs = await engine._check_single_host(
                host, tpl.checks or [], client, item_svc, history_svc, task)
        except Exception as e:
            logger.warning(f"[biz] 节点 {node.name}({node.id}) 模板 {tpl.name} 执行失败（已隔离）: {e}")
            continue
        for r in rs:
            r.node_id = node.id
        out.extend(rs)
    return out


async def _run_app_node(node: BizNode, item_svc: ItemService, task: InspectionTask,
                        live: dict[int, dict[str, str]]) -> list[InspectionResult]:
    """应用节点：逐 app_item 落结果（lastvalue 展示 + 触发器状态判级）。"""
    if node.host_id is None or not node.app_items:
        return []
    keys = [it.get("key_", "") for it in node.app_items if it.get("key_")]
    items = await item_svc.get_by_keys(node.host_id, keys) if keys else []
    by_key = {it.get("key_", ""): it for it in items}
    live_host = live.get(node.host_id, {})
    out: list[InspectionResult] = []
    for it in node.app_items:
        key = it.get("key_", "")
        if not key:
            continue
        zitem = by_key.get(key) or {}
        iid = zitem.get("itemid")
        out.append(InspectionResult(
            task_id=task.id,
            node_id=node.id,
            host_id=node.host_id,
            host_name=node.host_name or zitem.get("name") or f"host{node.host_id}",
            check_type="app_item",
            check_name=it.get("name") or key,
            item_key=key,
            item_id=int(iid) if iid else None,
            current_value=zitem.get("lastvalue") or "N/A",
            unit=zitem.get("units", ""),
            severity=Severity(live_host.get(key, "unknown")),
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
        tids = {tid for n in nodes if n.node_type == "device"
                for tid in (n.template_ids or []) if isinstance(tid, int)}
        templates = {t.id: t for t in db.query(InspectionTemplate)
                     .filter(InspectionTemplate.id.in_(tids or [-1]),
                             InspectionTemplate.enabled == True).all()}
        async with ZabbixClient(url=zx.url, timeout=zx.timeout, verify=zx.verify) as client:
            client._auth_token = zx._auth_token
            engine = InspectionEngine(zx._auth_token, api_url=zx.url,
                                      timeout=zx.timeout, verify=zx.verify)
            host_svc = HostService(client)
            item_svc = ItemService(client)
            history_svc = HistoryService(client)
            live = await _live_app_signals(client, nodes)
            host_cache: dict[int, dict] = {}
            for node in nodes:
                try:
                    if node.node_type == "device":
                        rs = await _run_device_node(node, templates, engine, client,
                                                    host_svc, item_svc, history_svc,
                                                    task, host_cache)
                    else:
                        rs = await _run_app_node(node, item_svc, task, live)
                    results.extend(rs)
                except Exception as e:
                    logger.warning(f"[biz] 节点 {node.name}({node.id}) 巡检失败（已隔离）: {e}")
    except Exception as e:
        logger.exception("业务巡检执行失败")
        task.status = TaskStatus.FAILED
        task.error_message = str(e)
        task.finished_at = datetime.now()
        task.duration_seconds = (task.finished_at - task.started_at).total_seconds()
        db.commit()
        db.refresh(task)
        await _alert_biz_failure(plan_id, chain, task)
        return task

    for r in results:
        db.add(r)
    if results:
        score_result = HealthScorer().calculate(results)
        task.total_hosts = score_result["total_hosts"]
        task.total_checks = score_result["total_checks"]
        task.healthy_count = score_result["healthy_count"]
        task.warning_count = score_result["warning_count"]
        task.error_count = score_result["error_count"]
        task.critical_count = score_result["critical_count"]
        task.overall_score = score_result["overall_score"]
    else:
        # 无数据语义与设备巡检一致：不按 0 分收尾，overall_score=None 不参与均分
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