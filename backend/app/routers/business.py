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
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.models import (
    BizChain, BizNode, BizEdge, InspectionResult, InspectionTemplate,
)
from app.routers.auth import get_current_user, require_role, get_zabbix_client, TokenPayload
from app.schemas.schemas import BizChainCreate, BizChainOut, BizChainSave, BizChainDetail
from app.zabbix.client import ItemService
from app.services import chain_state as cs
from app.services.biz_propagation import detect_cycle, chain_status

router = APIRouter()


def _collect_host_ids(nodes: list[BizNode]) -> set[int]:
    """全部需取结果的主机 id：设备节点 + 绑定主机的应用节点。"""
    return cs.collect_host_ids(nodes)


def _need_legacy_app_results(nodes: list[BizNode]) -> bool:
    """存在旧版兼容应用节点（无 host_id 或 app_items 空）才需全局结果。"""
    return cs.need_legacy_app_results(nodes)


def _get_chain_or_404(db: Session, chain_id: int, lock: bool = False) -> BizChain:
    query = db.query(BizChain).filter(BizChain.id == chain_id)
    if lock:
        query = query.with_for_update()
    chain = query.first()
    if not chain:
        raise HTTPException(status_code=404, detail="业务链不存在")
    return chain


# ─── 信号采集（批量，避免 N+1）─────────────────────────────

def _latest_results_by_host(db: Session, host_ids: set[int]) -> dict[int, list[InspectionResult]]:
    """每主机最近 completed 设备任务的结果（兼容包装）。"""
    return cs.latest_device_results_by_host(db, host_ids)[0]


def _latest_app_results(db: Session) -> list[InspectionResult]:
    """旧版兼容：全局最近 completed 设备任务结果（兼容包装）。"""
    return cs.latest_device_task_results(db)


async def _live_app_signals(nodes: list[BizNode]) -> dict[int, dict[str, str]]:
    """应用节点监控项的 Zabbix 实时状态（与业务巡检共用 chain_state 实现）。"""
    return await cs.live_signals_for_nodes(nodes, get_zabbix_client)


def _build_signals(nodes: list[BizNode],
                   host_results: dict[int, list[InspectionResult]],
                   app_results: list[InspectionResult],
                   live_signals: dict[int, dict[str, str]] | None = None,
                   node_results_by_node: dict[int, list[InspectionResult]] | None = None) -> dict[int, dict]:
    return cs.build_signals(nodes, host_results, app_results, live_signals,
                            node_results_by_node=node_results_by_node)


def _chain_task_context(db: Session, chains: list[BizChain]):
    """批量取各链最新 business 任务及其按节点分组结果。"""
    chain_tasks = cs.latest_business_tasks_by_chain(db, [c.id for c in chains])
    task_results = cs.results_by_node_for_tasks(db, {t.id for t in chain_tasks.values()})
    return chain_tasks, task_results


def _compute_chain(db: Session, chain: BizChain, nodes: list[BizNode],
                   host_results: dict[int, list[InspectionResult]],
                   app_results: list[InspectionResult],
                   live_signals: dict[int, dict[str, str]] | None = None,
                   chain_task=None, task_node_results: dict[int, list[InspectionResult]] | None = None,
                   device_task_ids: dict[int, int] | None = None) -> tuple[dict, dict[int, dict]]:
    """返回 (链状态, 每节点状态 dict)。

    设备节点优先采用该链最新 business 任务的节点级结果（且不早于该主机最新设备任务），
    与业务链报告同源；应用节点始终使用最近设备巡检结果 + Zabbix 实时信号。
    """
    node_results = None
    if chain_task is not None and task_node_results is not None:
        chosen: dict[int, list[InspectionResult]] = {}
        for n in nodes:
            if n.node_type != "device":
                continue
            latest_dev = (device_task_ids or {}).get(n.host_id, -1) if n.host_id is not None else -1
            if chain_task.id >= latest_dev:
                chosen[n.id] = task_node_results.get(n.id, [])
        if chosen:
            node_results = chosen
    return cs.evaluate_chain(db, chain, nodes, host_results, app_results,
                             live_signals, node_results_by_node=node_results)


def _node_out(n: BizNode, state: dict) -> dict:
    return {
        "id": n.id, "chain_id": n.chain_id, "name": n.name, "node_type": n.node_type,
        "host_id": n.host_id, "host_name": n.host_name or "",
        "template_ids": n.template_ids or [], "checks": n.checks or [],
        "app_items": n.app_items or [],
        "pos_x": n.pos_x or 0.0, "pos_y": n.pos_y or 0.0, "state": state,
    }


def _chain_out(chain: BizChain, node_count: int, status: dict,
               nodes: list[BizNode] | None = None) -> dict:
    blame_name = ""
    blame_id = (status or {}).get("blame_node_id")
    if blame_id is not None:
        node = next((n for n in (nodes or []) if n.id == blame_id), None)
        blame_name = node.name if node else f"#{blame_id}"
    return {
        "id": chain.id, "name": chain.name, "description": chain.description or "",
        "critical": bool(chain.critical), "sort_order": chain.sort_order or 0,
        "root_node_ids": chain.root_node_ids or [], "node_count": node_count,
        "version": int(chain.version or 1),
        "status": status, "blame_node_name": blame_name,
    }


def _detail_out(db: Session, chain: BizChain, nodes: list[BizNode],
                node_states: dict[int, dict], status: dict) -> dict:
    edges = db.query(BizEdge).filter(BizEdge.chain_id == chain.id).order_by(BizEdge.id).all()
    out = _chain_out(chain, len(nodes), status, nodes)
    out["nodes"] = [_node_out(n, node_states.get(n.id, {})) for n in nodes]
    out["edges"] = [{"id": e.id, "chain_id": e.chain_id, "source_id": e.source_id,
                     "target_id": e.target_id, "strength": e.strength,
                     "item_links": e.item_links or [],
                     "source_side": e.source_side, "target_side": e.target_side,
                     "style": e.style} for e in edges]
    return out


def _node_item_keys(node: BizNode,
                    template_item_keys: dict[int, set[str]]) -> set[str] | None:
    """节点可被 item_links 引用的监控项 key 集合。

    应用节点：app_items 优先，空时回退旧 checks（与前端 nodeItemKeys 口径一致）。
    设备节点：绑定模板 checks 的 item_key 并集；未绑定模板的旧设备节点返回 None，
    表示无从校验（保留历史数据兼容，不阻断保存）。
    """
    if node.node_type == "application":
        if node.app_items:
            return {
                str(it.get("key_") or "").strip()
                for it in node.app_items
                if isinstance(it, dict) and str(it.get("key_") or "").strip()
            }
        return {
            str(c.get("item_key") or "").strip()
            for c in (node.checks or [])
            if isinstance(c, dict) and str(c.get("item_key") or "").strip()
        }
    if not node.template_ids:
        return None
    keys: set[str] = set()
    for tid in node.template_ids:
        keys |= template_item_keys.get(tid, set())
    return keys


def _validate_item_links(links: list[dict], src_node: BizNode, tgt_node: BizNode,
                         template_item_keys: dict[int, set[str]]) -> list[dict]:
    """校验并规整监控项级关联，拒绝空 key、重复项与不属于节点可选监控项的 key。"""
    if not links:
        return []
    src_keys = _node_item_keys(src_node, template_item_keys)
    tgt_keys = _node_item_keys(tgt_node, template_item_keys)
    out: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for raw in links:
        link = raw if isinstance(raw, dict) else {}
        source_key = str(link.get("source_key") or "").strip()
        target_key = str(link.get("target_key") or "").strip()
        if not source_key or not target_key:
            raise HTTPException(status_code=400, detail="监控项级关联缺少监控项 Key")
        if src_keys is not None and source_key not in src_keys:
            raise HTTPException(
                status_code=400,
                detail=f"监控项级关联 source_key「{source_key}」不属于节点「{src_node.name}」的监控项",
            )
        if tgt_keys is not None and target_key not in tgt_keys:
            raise HTTPException(
                status_code=400,
                detail=f"监控项级关联 target_key「{target_key}」不属于节点「{tgt_node.name}」的监控项",
            )
        pair = (source_key, target_key)
        if pair in seen:
            raise HTTPException(
                status_code=400,
                detail=f"监控项级关联重复: {source_key} → {target_key}",
            )
        seen.add(pair)
        out.append({"source_key": source_key, "target_key": target_key})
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
    host_results, dev_task_ids = cs.latest_device_results_by_host(
        db, _collect_host_ids(nodes))
    app_results = _latest_app_results(db) if _need_legacy_app_results(nodes) else []
    live = await _live_app_signals(nodes)
    chain_tasks, task_results = _chain_task_context(db, chains)
    out = []
    for c in chains:
        cnodes = nodes_by_chain.get(c.id, [])
        ct = chain_tasks.get(c.id)
        status, _ = _compute_chain(
            db, c, cnodes, host_results, app_results, live,
            chain_task=ct, task_node_results=task_results.get(ct.id) if ct else None,
            device_task_ids=dev_task_ids)
        out.append(_chain_out(c, len(cnodes), status, cnodes))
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
    host_results, dev_task_ids = cs.latest_device_results_by_host(
        db, _collect_host_ids(nodes))
    app_results = _latest_app_results(db) if _need_legacy_app_results(nodes) else []
    live = await _live_app_signals(nodes)
    chain_tasks, task_results = _chain_task_context(db, [chain])
    ct = chain_tasks.get(chain.id)
    status, node_states = _compute_chain(
        db, chain, nodes, host_results, app_results, live,
        chain_task=ct, task_node_results=task_results.get(ct.id) if ct else None,
        device_task_ids=dev_task_ids)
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
    乐观锁：请求携带 version 时必须与库内版本一致，否则 409 且不落任何修改。
    """
    # 行锁串行化并发保存：后到事务等前一事务提交后读到新版本，从而返回 409
    chain = _get_chain_or_404(db, chain_id, lock=True)
    if data.version is not None and data.version != (chain.version or 1):
        raise HTTPException(
            status_code=409,
            detail=f"业务链已被其他用户修改（当前版本 {chain.version or 1}，提交版本 {data.version}），请刷新后重试",
        )

    # 绑定模板必须真实存在；同时缓存各模板可用监控项 key 供 item_links 校验
    template_ids = {
        tid for nd in data.nodes if nd.node_type == "device"
        for tid in (nd.template_ids or [])
    }
    template_item_keys: dict[int, set[str]] = {}
    if template_ids:
        tpl_rows = db.query(InspectionTemplate).filter(
            InspectionTemplate.id.in_(template_ids)).all()
        found_tpl_ids = {t.id for t in tpl_rows}
        missing_tpl_ids = sorted(template_ids - found_tpl_ids)
        if missing_tpl_ids:
            raise HTTPException(
                status_code=400,
                detail=f"关联的巡检模板不存在: {', '.join(str(i) for i in missing_tpl_ids)}",
            )
        for tpl in tpl_rows:
            template_item_keys[tpl.id] = {
                str(c.get("item_key") or "").strip()
                for c in (tpl.checks or [])
                if isinstance(c, dict) and str(c.get("item_key") or "").strip()
            }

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
    nodes_by_id: dict[int, BizNode] = {}
    for nd in data.nodes:
        if nd.id is not None and nd.id > 0:
            node = old_nodes.get(nd.id)
            if node is None:
                db.rollback()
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
            nodes_by_id[node.id] = node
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
        nodes_by_id[node.id] = node

    for nid in old_nodes.keys() - keep_nodes:
        db.delete(old_nodes[nid])
    db.flush()

    def _map(nid: int) -> int:
        if nid in id_map:
            return id_map[nid]
        raise HTTPException(status_code=400, detail=f"边引用了不存在的节点: {nid}")

    keep_edges: set[int] = set()
    edge_dicts = []
    seen_pairs: set[tuple[int, int]] = set()
    for ed in data.edges:
        try:
            src, tgt = _map(ed.source_id), _map(ed.target_id)
        except HTTPException:
            db.rollback()
            raise
        if src == tgt:
            db.rollback()
            raise HTTPException(status_code=400, detail="依赖关系存在环: 节点不能依赖自身")
        pair = (src, tgt)
        if pair in seen_pairs:
            db.rollback()
            raise HTTPException(
                status_code=400,
                detail="依赖关系重复: 同一对节点之间只能有一条依赖边",
            )
        seen_pairs.add(pair)
        try:
            item_links = _validate_item_links(
                ed.item_links, nodes_by_id[src], nodes_by_id[tgt], template_item_keys)
        except HTTPException:
            db.rollback()
            raise
        if ed.id is not None and ed.id > 0:
            edge = old_edges.get(ed.id)
            if edge is None:
                db.rollback()
                raise HTTPException(status_code=400, detail=f"依赖边不存在: {ed.id}")
            edge.source_id, edge.target_id, edge.strength = src, tgt, ed.strength
            edge.item_links = item_links
            edge.source_side, edge.target_side = ed.source_side, ed.target_side
            edge.style = ed.style
        else:
            edge = BizEdge(chain_id=chain_id, source_id=src, target_id=tgt, strength=ed.strength,
                           item_links=item_links, source_side=ed.source_side,
                           target_side=ed.target_side, style=ed.style)
            db.add(edge)
            db.flush()
        keep_edges.add(edge.id)
        edge_dicts.append({"source_id": src, "target_id": tgt, "strength": ed.strength})

    for eid in old_edges.keys() - keep_edges:
        db.delete(old_edges[eid])

    if data.root_node_ids is not None:
        try:
            mapped_roots = [_map(i) for i in data.root_node_ids]
        except HTTPException:
            db.rollback()
            raise
        if len(set(mapped_roots)) != len(mapped_roots):
            db.rollback()
            raise HTTPException(status_code=400, detail="根节点列表存在重复节点")
        chain.root_node_ids = mapped_roots

    # DAG 校验（基于映射后的真实 id；成环回滚整个事务）
    cycle = detect_cycle([{"id": i} for i in keep_nodes], edge_dicts)
    if cycle:
        db.rollback()
        raise HTTPException(status_code=400, detail=f"依赖关系存在环: {cycle}")

    chain.version = int(chain.version or 1) + 1
    db.commit()
    db.refresh(chain)
    nodes = db.query(BizNode).filter(BizNode.chain_id == chain_id).order_by(BizNode.id).all()
    host_results, dev_task_ids = cs.latest_device_results_by_host(
        db, _collect_host_ids(nodes))
    app_results = _latest_app_results(db) if _need_legacy_app_results(nodes) else []
    live = await _live_app_signals(nodes)
    chain_tasks, task_results = _chain_task_context(db, [chain])
    ct = chain_tasks.get(chain.id)
    status, node_states = _compute_chain(
        db, chain, nodes, host_results, app_results, live,
        chain_task=ct, task_node_results=task_results.get(ct.id) if ct else None,
        device_task_ids=dev_task_ids)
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
    host_results, dev_task_ids = cs.latest_device_results_by_host(
        db, _collect_host_ids(nodes))
    app_results = _latest_app_results(db) if _need_legacy_app_results(nodes) else []
    live = await _live_app_signals(nodes)
    chain_tasks, task_results = _chain_task_context(db, [chain])
    ct = chain_tasks.get(chain.id)
    status, node_states = _compute_chain(
        db, chain, nodes, host_results, app_results, live,
        chain_task=ct, task_node_results=task_results.get(ct.id) if ct else None,
        device_task_ids=dev_task_ids)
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