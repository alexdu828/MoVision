"""业务链路由（业务视图 P1：定义层 CRUD + 状态现算）。

链是纯定义层：节点/边整体保存（前端新建节点用负数临时 id，后端事务内映射真实 id），
DAG 校验拒绝成环；状态不落库，渲染时从巡检结果经传播引擎现算。

状态信号口径：
- 设备节点：该主机最近 completed 任务的结果，按 health_scorer 口径
  （healthy100/warning60/error30/critical0/unknown50）取均值 → score_to_severity 判级；
  items 为该主机全部结果的 item_key→severity（监控项级关联判定用）。
- 应用节点：host_id 绑定主机时按 app_items 的 key_ 匹配该主机结果，取逐监控项 items
  与最严重 severity；app_items 空时回退旧 checks（type+item_key 全局匹配，兼容）。

边 item_links=[{source_key,target_key}] 非空时为监控项级关联（透传传播引擎）；空=节点级。
查询控制：一次取全部相关主机最近任务结果，内存分组，避免 N+1。
"""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.models import (
    BizChain, BizNode, BizEdge, InspectionResult, InspectionTask, Severity, TaskStatus,
)
from app.routers.auth import get_current_user, require_role, get_zabbix_client, TokenPayload
from app.schemas.schemas import BizChainCreate, BizChainOut, BizChainSave, BizChainDetail
from app.zabbix.client import ItemService
from app.services.biz_propagation import (
    SEV_RANK, detect_cycle, propagate, chain_status, score_to_severity,
)
from app.services.health_scorer import SEVERITY_SCORE

router = APIRouter()

_SEV_VALUE = {s.value: s for s in Severity}


def _sev_str(s) -> str:
    return s.value if isinstance(s, Severity) else str(s)


def _collect_host_ids(nodes: list[BizNode]) -> set[int]:
    """全部需取结果的主机 id：设备节点 + 绑定主机的应用节点。"""
    return {n.host_id for n in nodes if n.host_id is not None}


def _need_legacy_app_results(nodes: list[BizNode]) -> bool:
    """存在旧版兼容应用节点（无 host_id 或 app_items 空）才需全局结果。"""
    return any(n.node_type == "application" and (n.host_id is None or not n.app_items)
               for n in nodes)


def _get_chain_or_404(db: Session, chain_id: int) -> BizChain:
    chain = db.query(BizChain).filter(BizChain.id == chain_id).first()
    if not chain:
        raise HTTPException(status_code=404, detail="业务链不存在")
    return chain


# ─── 信号采集（批量，避免 N+1）─────────────────────────────

def _latest_results_by_host(db: Session, host_ids: set[int]) -> dict[int, list[InspectionResult]]:
    """每主机最近 completed 任务的结果：一次聚合取各主机最新任务 id，再一次取结果。"""
    if not host_ids:
        return {}
    sub = (
        db.query(InspectionResult.host_id, func.max(InspectionTask.id).label("task_id"))
        .join(InspectionTask, InspectionResult.task_id == InspectionTask.id)
        .filter(InspectionTask.status == TaskStatus.COMPLETED,
                InspectionTask.trigger_type != "test",
                InspectionResult.host_id.in_(host_ids))
        .group_by(InspectionResult.host_id)
        .subquery()
    )
    rows = (
        db.query(InspectionResult)
        .join(sub, (InspectionResult.task_id == sub.c.task_id)
                   & (InspectionResult.host_id == sub.c.host_id))
        .all()
    )
    out: dict[int, list[InspectionResult]] = {}
    for r in rows:
        out.setdefault(r.host_id, []).append(r)
    return out


def _latest_app_results(db: Session) -> list[InspectionResult]:
    """旧版兼容：应用节点无 host_id 或 app_items 空时，取全局最近 completed 任务结果按 type+item_key 匹配。"""
    task = (
        db.query(InspectionTask)
        .filter(InspectionTask.status == TaskStatus.COMPLETED,
                InspectionTask.trigger_type != "test")
        .order_by(InspectionTask.id.desc())
        .first()
    )
    if not task:
        return []
    return db.query(InspectionResult).filter(InspectionResult.task_id == task.id).all()


# Zabbix trigger severity → 本系统 severity（0未分类/1信息→healthy，2警告→warning，
# 3一般→error，4严重/5灾难→critical）
_ZBX_SEV_MAP = {0: "healthy", 1: "healthy", 2: "warning", 3: "error", 4: "critical", 5: "critical"}


async def _live_app_signals(nodes: list[BizNode]) -> dict[int, dict[str, str]]:
    """应用节点监控项的 Zabbix 实时状态（巡检未覆盖时的信号源）。

    按 app_items 的 itemid 查关联触发器的当前问题：有活跃 problem 取最严重 severity，
    无 problem = healthy（触发器未告警）。返回 {host_id: {item_key: severity}}。
    Zabbix 不可达静默降级为空（状态回退巡检结果/unknown，不阻断页面）。
    """
    app_nodes = [n for n in nodes if n.node_type == "application" and n.host_id and n.app_items]
    if not app_nodes:
        return {}
    itemids: set[str] = set()
    key_by_itemid: dict[str, str] = {}
    host_by_itemid: dict[str, int] = {}
    for n in app_nodes:
        for it in n.app_items:
            iid = str(it.get("itemid", ""))
            key = it.get("key_", "")
            if iid and key:
                itemids.add(iid)
                key_by_itemid[iid] = key
                host_by_itemid[iid] = n.host_id
    if not itemids:
        return {}
    try:
        async with await get_zabbix_client() as client:
            triggers = await client.call("trigger.get", {
                "output": ["triggerid", "priority", "value"],
                "itemids": sorted(itemids),
                "selectItems": ["itemid"],
                "active": True,
            })
            problem_tids = [t["triggerid"] for t in triggers if str(t.get("value")) == "1"]
            sev_by_tid: dict[str, int] = {}
            if problem_tids:
                problems = await client.call("problem.get", {
                    "output": ["objectid", "severity"],
                    "objectids": problem_tids,
                    "recent": False,
                    "limit": 1000,
                })
                for p in problems:
                    tid = str(p.get("objectid", ""))
                    sev = int(p.get("severity", 0))
                    sev_by_tid[tid] = max(sev_by_tid.get(tid, 0), sev)
            out: dict[int, dict[str, str]] = {}
            # 有触发器覆盖的项初始化为 healthy（触发器存在但未告警=正常）；
            # 无触发器覆盖的项不置位（保持 unknown，无监控≠正常）
            for t in triggers:
                tid = str(t.get("triggerid", ""))
                sev = _ZBX_SEV_MAP.get(sev_by_tid[tid], "healthy") if tid in sev_by_tid else "healthy"
                for it in t.get("items") or []:
                    iid = str(it.get("itemid", ""))
                    key = key_by_itemid.get(iid)
                    hid = host_by_itemid.get(iid)
                    if key and hid is not None:
                        cur = out.setdefault(hid, {}).get(key)
                        if cur is None or SEV_RANK.get(sev, -1) > SEV_RANK.get(cur, -1):
                            out[hid][key] = sev
            return out
    except Exception:
        return {}

def _build_signals(nodes: list[BizNode],
                   host_results: dict[int, list[InspectionResult]],
                   app_results: list[InspectionResult],
                   live_signals: dict[int, dict[str, str]] | None = None) -> dict[int, dict]:
    """节点 → 传播引擎信号 {severity, score, items}（items 为逐监控项 severity）。"""
    app_index: dict[tuple[str, str], list[str]] = {}
    for r in app_results:
        app_index.setdefault((r.check_type, r.item_key or ""), []).append(_sev_str(r.severity))
    signals: dict[int, dict] = {}
    for n in nodes:
        if n.node_type == "device":
            rs = host_results.get(n.host_id) if n.host_id is not None else None
            if rs:
                score = sum(SEVERITY_SCORE.get(r.severity, 50) for r in rs) / len(rs)
                signals[n.id] = {"severity": score_to_severity(score), "score": score,
                                 "items": {r.item_key: _sev_str(r.severity)
                                           for r in rs if r.item_key}}
            else:
                signals[n.id] = {"severity": "unknown", "score": None, "items": {}}
        elif n.host_id is not None and n.app_items:
            # 应用节点绑定主机：信号双源——巡检结果（模板覆盖的项）+ Zabbix 实时触发器状态
            # （巡检未覆盖的项）。逐监控项取两源最严重；无任一源 = unknown。
            rs = host_results.get(n.host_id) or []
            by_key: dict[str, list[str]] = {}
            for r in rs:
                if r.item_key:
                    by_key.setdefault(r.item_key, []).append(_sev_str(r.severity))
            live = (live_signals or {}).get(n.host_id, {})
            items: dict[str, str] = {}
            for it in n.app_items:
                key = it.get("key_", "")
                if not key:
                    continue
                cands = list(by_key.get(key) or [])
                if key in live:
                    cands.append(live[key])
                if cands:
                    items[key] = max(cands, key=lambda s: SEV_RANK.get(s, -1))
            worst = max(items.values(), key=lambda s: SEV_RANK.get(s, -1), default="unknown")
            signals[n.id] = {"severity": worst, "score": None, "items": items}
        else:
            # 旧版兼容：无 host_id 或 app_items 空，回退 checks 全局 type+item_key 匹配
            worst = "unknown"
            for c in n.checks or []:
                for sev in app_index.get((c.get("type", ""), c.get("item_key", "")), []):
                    if SEV_RANK.get(sev, -1) > SEV_RANK.get(worst, -1):
                        worst = sev
            signals[n.id] = {"severity": worst, "score": None, "items": {}}
    return signals


def _compute_chain(db: Session, chain: BizChain, nodes: list[BizNode],
                   host_results: dict[int, list[InspectionResult]],
                   app_results: list[InspectionResult],
                   live_signals: dict[int, dict[str, str]] | None = None) -> tuple[dict, dict[int, dict]]:
    """返回 (链状态, 每节点状态 dict)。"""
    signals = _build_signals(nodes, host_results, app_results, live_signals)
    node_dicts = [{"id": n.id, "node_type": n.node_type} for n in nodes]
    edge_dicts = [{"source_id": e.source_id, "target_id": e.target_id, "strength": e.strength,
                   "item_links": e.item_links or []}
                  for e in db.query(BizEdge).filter(BizEdge.chain_id == chain.id).all()]
    states = propagate(node_dicts, edge_dicts, signals)
    status = chain_status(states, chain.root_node_ids or [])
    node_states = {
        nid: {"base": st.base, "final": st.final, "blame_path": st.blame_path, "score": st.score}
        for nid, st in states.items()
    }
    return status, node_states


def _node_out(n: BizNode, state: dict) -> dict:
    return {
        "id": n.id, "chain_id": n.chain_id, "name": n.name, "node_type": n.node_type,
        "host_id": n.host_id, "host_name": n.host_name or "",
        "template_ids": n.template_ids or [], "checks": n.checks or [],
        "app_items": n.app_items or [],
        "pos_x": n.pos_x or 0.0, "pos_y": n.pos_y or 0.0, "state": state,
    }


def _chain_out(chain: BizChain, node_count: int, status: dict) -> dict:
    return {
        "id": chain.id, "name": chain.name, "description": chain.description or "",
        "critical": bool(chain.critical), "sort_order": chain.sort_order or 0,
        "root_node_ids": chain.root_node_ids or [], "node_count": node_count,
        "status": status,
    }


def _detail_out(db: Session, chain: BizChain, nodes: list[BizNode],
                node_states: dict[int, dict], status: dict) -> dict:
    edges = db.query(BizEdge).filter(BizEdge.chain_id == chain.id).order_by(BizEdge.id).all()
    out = _chain_out(chain, len(nodes), status)
    out["nodes"] = [_node_out(n, node_states.get(n.id, {})) for n in nodes]
    out["edges"] = [{"id": e.id, "chain_id": e.chain_id, "source_id": e.source_id,
                     "target_id": e.target_id, "strength": e.strength,
                     "item_links": e.item_links or [],
                     "source_side": e.source_side, "target_side": e.target_side,
                     "style": e.style} for e in edges]
    return out


# ─── 端点 ─────────────────────────────────────────────────

@router.get("/chains", response_model=list[BizChainOut])
async def list_chains(
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """链列表（含现算状态）。一次取全部相关主机最近任务结果，内存分组，避免 N+1。"""
    chains = db.query(BizChain).order_by(BizChain.sort_order, BizChain.id).all()
    if not chains:
        return []
    nodes = db.query(BizNode).filter(BizNode.chain_id.in_([c.id for c in chains])).all()
    nodes_by_chain: dict[int, list[BizNode]] = {}
    for n in nodes:
        nodes_by_chain.setdefault(n.chain_id, []).append(n)
    host_results = _latest_results_by_host(db, _collect_host_ids(nodes))
    app_results = _latest_app_results(db) if _need_legacy_app_results(nodes) else []
    live = await _live_app_signals(nodes)
    out = []
    for c in chains:
        cnodes = nodes_by_chain.get(c.id, [])
        status, _ = _compute_chain(db, c, cnodes, host_results, app_results, live)
        out.append(_chain_out(c, len(cnodes), status))
    return out


@router.post("/chains", response_model=BizChainOut, status_code=201)
async def create_chain(
    data: BizChainCreate,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """创建业务链（空图，节点/边经整体保存写入）。"""
    chain = BizChain(name=data.name, description=data.description,
                     critical=data.critical, sort_order=data.sort_order)
    db.add(chain)
    db.commit()
    db.refresh(chain)
    return _chain_out(chain, 0, chain_status({}, []))


@router.get("/chains/{chain_id}", response_model=BizChainDetail)
async def get_chain(
    chain_id: int,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """链详情：定义 + 每节点现算状态。"""
    chain = _get_chain_or_404(db, chain_id)
    nodes = db.query(BizNode).filter(BizNode.chain_id == chain_id).order_by(BizNode.id).all()
    host_results = _latest_results_by_host(db, _collect_host_ids(nodes))
    app_results = _latest_app_results(db) if _need_legacy_app_results(nodes) else []
    live = await _live_app_signals(nodes)
    status, node_states = _compute_chain(db, chain, nodes, host_results, app_results, live)
    return _detail_out(db, chain, nodes, node_states, status)


@router.put("/chains/{chain_id}", response_model=BizChainDetail)
async def save_chain(
    chain_id: int,
    data: BizChainSave,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """整体保存：事务内 diff 增删改节点/边。

    负数临时 id（前端新建节点）先落库得真实 id，建映射表；边引用与 root_node_ids
    同过映射。本次未出现的旧节点/边删除。DAG 校验成环 400。
    """
    chain = _get_chain_or_404(db, chain_id)

    # 链级字段（未提供则保留）
    if data.name is not None:
        chain.name = data.name
    if data.description is not None:
        chain.description = data.description
    if data.critical is not None:
        chain.critical = data.critical
    if data.sort_order is not None:
        chain.sort_order = data.sort_order

    old_nodes = {n.id: n for n in db.query(BizNode).filter(BizNode.chain_id == chain_id).all()}
    old_edges = {e.id: e for e in db.query(BizEdge).filter(BizEdge.chain_id == chain_id).all()}

    id_map: dict[int, int] = {}
    keep_nodes: set[int] = set()
    for nd in data.nodes:
        if nd.id is not None and nd.id > 0:
            node = old_nodes.get(nd.id)
            if node is None:
                raise HTTPException(status_code=400, detail=f"节点不存在: {nd.id}")
            node.name = nd.name
            node.node_type = nd.node_type
            node.host_id = nd.host_id
            node.host_name = nd.host_name
            node.template_ids = nd.template_ids
            node.checks = nd.checks
            node.app_items = nd.app_items
            node.pos_x = nd.pos_x
            node.pos_y = nd.pos_y
            id_map[nd.id] = nd.id
        else:
            node = BizNode(chain_id=chain_id, name=nd.name, node_type=nd.node_type,
                           host_id=nd.host_id, host_name=nd.host_name,
                           template_ids=nd.template_ids, checks=nd.checks,
                           app_items=nd.app_items,
                           pos_x=nd.pos_x, pos_y=nd.pos_y)
            db.add(node)
            db.flush()
            if nd.id is not None:
                id_map[nd.id] = node.id
        keep_nodes.add(node.id)

    for nid in old_nodes.keys() - keep_nodes:
        db.delete(old_nodes[nid])
    db.flush()

    def _map(nid: int) -> int:
        if nid in id_map:
            return id_map[nid]
        raise HTTPException(status_code=400, detail=f"边引用了不存在的节点: {nid}")

    keep_edges: set[int] = set()
    edge_dicts = []
    for ed in data.edges:
        src, tgt = _map(ed.source_id), _map(ed.target_id)
        if src == tgt:
            raise HTTPException(status_code=400, detail="依赖关系存在环: 节点不能依赖自身")
        if ed.id is not None and ed.id > 0:
            edge = old_edges.get(ed.id)
            if edge is None:
                raise HTTPException(status_code=400, detail=f"依赖边不存在: {ed.id}")
            edge.source_id, edge.target_id, edge.strength = src, tgt, ed.strength
            edge.item_links = ed.item_links
            edge.source_side, edge.target_side = ed.source_side, ed.target_side
            edge.style = ed.style
        else:
            edge = BizEdge(chain_id=chain_id, source_id=src, target_id=tgt, strength=ed.strength,
                           item_links=ed.item_links, source_side=ed.source_side,
                           target_side=ed.target_side, style=ed.style)
            db.add(edge)
            db.flush()
        keep_edges.add(edge.id)
        edge_dicts.append({"source_id": src, "target_id": tgt, "strength": ed.strength})

    for eid in old_edges.keys() - keep_edges:
        db.delete(old_edges[eid])

    if data.root_node_ids is not None:
        chain.root_node_ids = [_map(i) for i in data.root_node_ids]

    # DAG 校验（基于映射后的真实 id；成环回滚整个事务）
    cycle = detect_cycle([{"id": i} for i in keep_nodes], edge_dicts)
    if cycle:
        db.rollback()
        raise HTTPException(status_code=400, detail=f"依赖关系存在环: {cycle}")

    db.commit()
    db.refresh(chain)
    nodes = db.query(BizNode).filter(BizNode.chain_id == chain_id).order_by(BizNode.id).all()
    host_results = _latest_results_by_host(db, _collect_host_ids(nodes))
    app_results = _latest_app_results(db) if _need_legacy_app_results(nodes) else []
    live = await _live_app_signals(nodes)
    status, node_states = _compute_chain(db, chain, nodes, host_results, app_results, live)
    return _detail_out(db, chain, nodes, node_states, status)


@router.delete("/chains/{chain_id}")
async def delete_chain(
    chain_id: int,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """删除链（显式级联删节点/边，不依赖 DB 外键行为）。"""
    chain = _get_chain_or_404(db, chain_id)
    db.query(BizEdge).filter(BizEdge.chain_id == chain_id).delete(synchronize_session=False)
    db.query(BizNode).filter(BizNode.chain_id == chain_id).delete(synchronize_session=False)
    db.delete(chain)
    db.commit()
    return {"ok": True}


@router.get("/chains/{chain_id}/status")
async def get_chain_status(
    chain_id: int,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """轻量状态刷新（画布轮询用）：链状态 + 每节点状态。"""
    chain = _get_chain_or_404(db, chain_id)
    nodes = db.query(BizNode).filter(BizNode.chain_id == chain_id).all()
    host_results = _latest_results_by_host(db, _collect_host_ids(nodes))
    app_results = _latest_app_results(db) if _need_legacy_app_results(nodes) else []
    live = await _live_app_signals(nodes)
    status, node_states = _compute_chain(db, chain, nodes, host_results, app_results, live)
    return {**status, "nodes": node_states}


@router.get("/host-items")
async def host_items(
    host_id: int,
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """主机监控项清单（应用节点监控项选择器用）：从 Zabbix item.get 拉取。"""
    try:
        async with await get_zabbix_client(user) as client:
            items = await ItemService(client).get_by_host(host_id)
    except HTTPException:
        raise   # 凭据不可用已是 502，原样透传（勿包成 401 触发前端退登）
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Zabbix 监控项拉取失败: {e}")
    return [{"itemid": i.get("itemid"), "key_": i.get("key_", ""), "name": i.get("name", ""),
             "units": i.get("units", ""), "lastvalue": i.get("lastvalue", "")} for i in items]