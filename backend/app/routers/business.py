"""业务链路由：定义层 CRUD + 状态现算。

业务链节点统一为「Zabbix 主机 + 监控项 + 健康触发器」：
- 节点基础健康状态来自所选触发器的 Zabbix 实时状态（多个触发器取最严重）；
- 节点监控项用于监控项级依赖关联与业务巡检明细；
- 同一业务链允许同一主机出现多个节点，状态按节点所选触发器分别计算。

边 item_links=[{source_key,target_key}] 非空时为监控项级关联；空=节点级。
"""

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.models import BizChain, BizIcon, BizNode, BizEdge
from app.routers.auth import get_current_user, require_role, get_zabbix_client, TokenPayload
from app.schemas.business import (
    BizAnnotation, BizChainCreate, BizChainOut, BizChainSave, BizChainDetail, BizIconOut,
)
from app.zabbix.client import ItemService, TriggerService
from app.services import chain_state as cs
from app.services.biz_group import (
    TARGET_HOST, TARGET_HOST_GROUP, TARGET_TYPES,
    normalize_item_keys, trigger_signature_token,
)
from app.services.biz_propagation import detect_cycle, chain_status

router = APIRouter()


def _get_chain_or_404(db: Session, chain_id: int, lock: bool = False) -> BizChain:
    query = db.query(BizChain).filter(BizChain.id == chain_id)
    if lock:
        query = query.with_for_update()
    chain = query.first()
    if not chain:
        raise HTTPException(status_code=404, detail="业务链不存在")
    return chain


async def _live_signals_detailed(nodes: list[BizNode], force: bool = False) -> tuple[dict, str | None]:
    """节点所选触发器的 Zabbix 实时状态及采集错误信息。"""
    return await cs.live_signals_for_nodes_detailed(nodes, get_zabbix_client, force=force)


async def _live_signals(nodes: list[BizNode], force: bool = False) -> dict:
    """节点所选触发器的 Zabbix 实时状态（同主机多节点按节点隔离）。"""
    signals, _ = await _live_signals_detailed(nodes, force=force)
    return signals


def _compute_chain(db: Session, chain: BizChain, nodes: list[BizNode],
                   live_signals: dict | None = None,
                   edges: list[BizEdge] | None = None) -> tuple[dict, dict[int, dict]]:
    """返回 (链状态, 每节点状态 dict)。"""
    return cs.evaluate_chain(db, chain, nodes, live_signals=live_signals, edges=edges)


def _node_out(n: BizNode, state: dict) -> dict:
    return {
        "id": n.id, "chain_id": n.chain_id, "name": n.name,
        "target_type": n.target_type or TARGET_HOST,
        "host_id": n.host_id, "host_name": n.host_name or "",
        "host_group_id": n.host_group_id,
        "host_group_name": n.host_group_name or "",
        "icon": n.icon or "",
        "metrics": n.metrics or [], "triggers": n.triggers or [],
        "pos_x": n.pos_x or 0.0, "pos_y": n.pos_y or 0.0,
        "width": float(n.width or 160), "height": float(n.height or 64),
        "style": n.style,
        "score_enabled": bool(getattr(n, "score_enabled", True)),
        "propagate_enabled": bool(getattr(n, "propagate_enabled", True)),
        "weight": float(getattr(n, "weight", 1.0) if getattr(n, "weight", None) is not None else 1.0),
        "state": state,
    }


def _chain_out(chain: BizChain, node_count: int, status: dict,
               nodes: list[BizNode] | None = None,
               status_error: str | None = None) -> dict:
    blame_name = ""
    blame_id = (status or {}).get("blame_node_id")
    if blame_id is not None:
        node = next((n for n in (nodes or []) if n.id == blame_id), None)
        blame_name = node.name if node else ""
    return {
        "id": chain.id, "name": chain.name, "description": chain.description or "",
        "critical": bool(chain.critical), "sort_order": chain.sort_order or 0,
        "root_node_ids": chain.root_node_ids or [], "node_count": node_count,
        "version": int(chain.version or 1),
        "status": status, "blame_node_name": blame_name,
        "status_error": status_error,
    }


def _detail_out(db: Session, chain: BizChain, nodes: list[BizNode],
                node_states: dict[int, dict], status: dict,
                edges: list[BizEdge] | None = None,
                status_error: str | None = None) -> dict:
    if edges is None:
        edges = db.query(BizEdge).filter(BizEdge.chain_id == chain.id).order_by(BizEdge.id).all()
    out = _chain_out(chain, len(nodes), status, nodes, status_error=status_error)
    out["nodes"] = [_node_out(n, node_states.get(n.id, {})) for n in nodes]
    out["edges"] = [{"id": e.id, "chain_id": e.chain_id, "source_id": e.source_id,
                     "target_id": e.target_id, "strength": e.strength,
                     "item_links": e.item_links or [],
                     "source_side": e.source_side, "target_side": e.target_side,
                     "style": e.style} for e in edges]
    out["annotations"] = list(chain.annotations or [])
    return out


def _clean_annotations(raw: list[BizAnnotation]) -> list[dict]:
    """规范化注释组件：保留已有正整数 id，临时/重复 id 分配新的唯一正整数。"""
    out: list[dict] = []
    used = {a.id for a in raw if a.id is not None and a.id > 0}
    next_id = max(used, default=0) + 1
    for a in raw:
        d = a.model_dump()
        aid = d.get("id")
        if aid is None or aid <= 0 or sum(1 for x in out if x["id"] == aid):
            while next_id in used:
                next_id += 1
            aid = next_id
            used.add(aid)
            next_id += 1
            d["id"] = aid
        out.append(d)
    return out


def _clean_metrics(raw: list[dict], node_name: str) -> list[dict]:
    out: list[dict] = []
    seen: set[str] = set()
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        itemid = str(item.get("itemid") or "").strip()
        key = str(item.get("key_") or "").strip()
        name = str(item.get("name") or "").strip() or key
        unit = str(item.get("unit", item.get("units")) or "").strip()
        if not key:
            raise HTTPException(
                status_code=400, detail=f"节点「{node_name}」的监控项信息不完整，请重新选择")
        uniq = itemid or key
        if uniq in seen:
            continue
        seen.add(uniq)
        out.append({"itemid": itemid, "key_": key, "name": name, "unit": unit})
    return out


def _clean_triggers(raw: list[dict], node_name: str) -> list[dict]:
    out: list[dict] = []
    seen: set[str] = set()
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        tid = str(item.get("triggerid") or "").strip()
        if not tid:
            raise HTTPException(
                status_code=400, detail=f"节点「{node_name}」的健康触发器信息不完整，请重新选择")
        description = str(item.get("description") or "").strip() or "未命名触发器"
        try:
            priority = int(item.get("priority") or 0)
        except (TypeError, ValueError):
            priority = 0
        raw_ids = item.get("itemids") or []
        if isinstance(raw_ids, str):
            raw_ids = [raw_ids]
        itemids = []
        for x in raw_ids:
            sx = str(x).strip()
            if sx and sx not in itemids:
                itemids.append(sx)
        if tid in seen:
            continue
        seen.add(tid)
        out.append({"triggerid": tid, "description": description,
                    "priority": priority, "itemids": itemids})
    return out


def _clean_group_metrics(raw: list[dict], node_name: str) -> list[dict]:
    """群组节点监控项：跨主机按 item key 识别，itemid 仅保留基准主机快照。"""
    out: list[dict] = []
    seen: set[str] = set()
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        key = str(item.get("key_") or "").strip()
        if not key:
            raise HTTPException(
                status_code=400, detail=f"节点「{node_name}」的监控项信息不完整，请重新选择")
        if key in seen:
            continue
        seen.add(key)
        itemid = str(item.get("itemid") or "").strip()
        name = str(item.get("name") or "").strip() or key
        unit = str(item.get("unit", item.get("units")) or "").strip()
        out.append({"itemid": itemid, "key_": key, "name": name, "unit": unit})
    return out


def _clean_group_triggers(raw: list[dict], node_name: str) -> list[dict]:
    """群组节点触发器：转换为 description + 关联 item key 的签名配置。"""
    out: list[dict] = []
    seen: set[str] = set()
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        description = str(item.get("description") or "").strip() or "未命名触发器"
        item_keys = normalize_item_keys(item.get("item_keys"))
        if not item_keys:
            raise HTTPException(
                status_code=400,
                detail=f"节点「{node_name}」的群组触发器未关联监控项，无法生成匹配签名",
            )
        signature = trigger_signature_token(description, item_keys)
        if signature in seen:
            continue
        seen.add(signature)
        tid = str(item.get("triggerid") or "").strip()
        try:
            priority = int(item.get("priority") or 0)
        except (TypeError, ValueError):
            priority = 0
        out.append({
            "triggerid": tid,
            "description": description,
            "priority": priority,
            "itemids": [],
            "item_keys": item_keys,
            "signature": signature,
        })
    return out


def _clean_icon(db: Session, raw: str | None) -> str:
    icon = str(raw or "").strip()
    if not icon:
        return ""
    if len(icon) > 100:
        raise HTTPException(status_code=400, detail="节点图标引用过长")
    if icon.startswith("preset:"):
        key = icon[7:].strip()
        if not key:
            raise HTTPException(status_code=400, detail="节点预设图标无效")
        return f"preset:{key}"
    if icon.startswith("custom:"):
        raw_id = icon[7:].strip()
        try:
            icon_id = int(raw_id)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="节点自定义图标无效")
        if icon_id <= 0 or db.get(BizIcon, icon_id) is None:
            raise HTTPException(status_code=400, detail="节点引用的自定义图标不存在")
        return f"custom:{icon_id}"
    raise HTTPException(status_code=400, detail="节点图标引用格式无效")


def _icon_out(row: BizIcon) -> dict:
    return {
        "id": row.id, "name": row.name or "", "mime": row.mime,
        "size": row.size or 0, "created_by": row.created_by or "",
        "created_at": row.created_at,
        "url": f"/api/v1/business/icons/{row.id}/image",
    }


def _metric_names(node: BizNode) -> dict[str, str]:
    return {
        str(m.get("key_") or "").strip(): str(m.get("name") or m.get("key_") or "").strip()
        for m in (node.metrics or []) if isinstance(m, dict) and str(m.get("key_") or "").strip()
    }


def _validate_item_links(links: list[dict], src_node: BizNode, tgt_node: BizNode) -> list[dict]:
    """校验并规整监控项级关联：仅允许节点所选监控项，提示使用可读名称。"""
    if not links:
        return []
    src_names = _metric_names(src_node)
    tgt_names = _metric_names(tgt_node)
    out: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for raw in links:
        link = raw if isinstance(raw, dict) else {}
        source_key = str(link.get("source_key") or "").strip()
        target_key = str(link.get("target_key") or "").strip()
        if not source_key or not target_key:
            raise HTTPException(status_code=400, detail="监控项级关联未选择完整监控项")
        if source_key not in src_names:
            raise HTTPException(
                status_code=400,
                detail=f"监控项级关联的源监控项不属于节点「{src_node.name}」",
            )
        if target_key not in tgt_names:
            raise HTTPException(
                status_code=400,
                detail=f"监控项级关联的目标监控项不属于节点「{tgt_node.name}」",
            )
        pair = (source_key, target_key)
        if pair in seen:
            raise HTTPException(
                status_code=400,
                detail=f"监控项级关联重复：「{src_names[source_key]}」→「{tgt_names[target_key]}」",
            )
        seen.add(pair)
        out.append({"source_key": source_key, "target_key": target_key})
    return out


@router.get("/chains", response_model=list[BizChainOut])
async def list_chains(
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """链列表（含现算状态）；一次采集全部节点触发器实时信号。"""
    chains = db.query(BizChain).order_by(BizChain.sort_order, BizChain.id).all()
    if not chains:
        return []
    nodes = db.query(BizNode).filter(BizNode.chain_id.in_([c.id for c in chains])).all()
    nodes_by_chain: dict[int, list[BizNode]] = {}
    for n in nodes:
        nodes_by_chain.setdefault(n.chain_id, []).append(n)
    # 一次批量加载全部边，避免每条链在 evaluate_chain 内单独查询造成 N+1。
    edges = (db.query(BizEdge)
             .filter(BizEdge.chain_id.in_([c.id for c in chains]))
             .order_by(BizEdge.id).all())
    edges_by_chain: dict[int, list[BizEdge]] = {}
    for e in edges:
        edges_by_chain.setdefault(e.chain_id, []).append(e)
    live, status_error = await _live_signals_detailed(nodes)
    out = []
    for c in chains:
        cnodes = nodes_by_chain.get(c.id, [])
        status, _ = _compute_chain(db, c, cnodes, live, edges_by_chain.get(c.id, []))
        out.append(_chain_out(c, len(cnodes), status, cnodes, status_error=status_error))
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
    from app.services.audit_service import audit
    audit(db, "biz_chain_create", user.sub, str(chain.id), f"name={chain.name}", commit=True)
    return _chain_out(chain, 0, chain_status({}, []))


@router.get("/chains/{chain_id}", response_model=BizChainDetail)
async def get_chain(
    chain_id: int,
    with_status: bool = True,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """链详情：定义 + 每节点现算状态。

    with_status=false 时跳过 Zabbix 实时采集，先返回定义层数据；调用方随后
    通过 /chains/{id}/status 异步补齐状态。默认 true 保持原有接口行为。
    """
    chain = _get_chain_or_404(db, chain_id)
    nodes = db.query(BizNode).filter(BizNode.chain_id == chain_id).order_by(BizNode.id).all()
    edges = db.query(BizEdge).filter(BizEdge.chain_id == chain_id).order_by(BizEdge.id).all()
    status_error: str | None = None
    if with_status:
        live, status_error = await _live_signals_detailed(nodes)
        status, node_states = _compute_chain(db, chain, nodes, live, edges)
    else:
        status, node_states = _compute_chain(db, chain, nodes, live_signals={}, edges=edges)
    return _detail_out(db, chain, nodes, node_states, status, edges,
                       status_error=status_error)


@router.put("/chains/{chain_id}", response_model=BizChainDetail)
async def save_chain(
    chain_id: int,
    data: BizChainSave,
    with_status: bool = True,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """整体保存：事务内 diff 增删改节点/边。

    负数临时 id（前端新建节点）先落库得真实 id，建映射表；边引用与 root_node_ids
    同过映射。本次未出现的旧节点/边删除。DAG 校验成环 400。
    乐观锁：请求携带 version 时必须与库内版本一致，否则 409 且不落任何修改。
    """
    chain = _get_chain_or_404(db, chain_id, lock=True)
    if data.version is not None and data.version != (chain.version or 1):
        raise HTTPException(
            status_code=409,
            detail=f"业务链已被其他用户修改（当前版本 {chain.version or 1}，提交版本 {data.version}），请刷新后重试",
        )

    if data.name is not None:
        chain.name = data.name
    if data.description is not None:
        chain.description = data.description
    if data.critical is not None:
        chain.critical = data.critical
    if data.sort_order is not None:
        chain.sort_order = data.sort_order
    if data.annotations is not None:
        chain.annotations = _clean_annotations(data.annotations)

    old_nodes = {n.id: n for n in db.query(BizNode).filter(BizNode.chain_id == chain_id).all()}
    old_edges = {e.id: e for e in db.query(BizEdge).filter(BizEdge.chain_id == chain_id).all()}

    cleaned: list[tuple[object, list[dict], list[dict], str, int | None, str, str]] = []
    for nd in data.nodes:
        target_type = nd.target_type or TARGET_HOST
        if target_type not in TARGET_TYPES:
            raise HTTPException(status_code=400, detail=f"节点「{nd.name}」目标类型无效")
        if target_type == TARGET_HOST_GROUP:
            if nd.host_group_id is None or int(nd.host_group_id) <= 0:
                raise HTTPException(status_code=400, detail=f"节点「{nd.name}」未选择主机群组")
            if nd.host_id is None:
                raise HTTPException(status_code=400, detail=f"节点「{nd.name}」未选择配置基准主机")
            metrics = _clean_group_metrics(nd.metrics, nd.name)
            triggers = _clean_group_triggers(nd.triggers, nd.name)
            group_id = int(nd.host_group_id)
            group_name = (nd.host_group_name or "").strip() or f"主机群组 #{group_id}"
        else:
            if nd.host_id is None:
                raise HTTPException(status_code=400, detail=f"节点「{nd.name}」未选择主机")
            metrics = _clean_metrics(nd.metrics, nd.name)
            triggers = _clean_triggers(nd.triggers, nd.name)
            group_id = None
            group_name = ""
        if not metrics:
            raise HTTPException(status_code=400, detail=f"节点「{nd.name}」未选择监控项")
        if not triggers:
            raise HTTPException(status_code=400, detail=f"节点「{nd.name}」未选择健康触发器")
        icon = _clean_icon(db, nd.icon)
        cleaned.append((nd, metrics, triggers, target_type, group_id, group_name, icon))

    id_map: dict[int, int] = {}
    keep_nodes: set[int] = set()
    nodes_by_id: dict[int, BizNode] = {}
    for nd, metrics, triggers, target_type, group_id, group_name, icon in cleaned:
        if nd.id is not None and nd.id > 0:
            node = old_nodes.get(nd.id)
            if node is None:
                db.rollback()
                raise HTTPException(status_code=400, detail="节点不存在或已失效，请刷新后重试")
            node.name = nd.name
            node.target_type = target_type
            node.host_id = nd.host_id
            node.host_name = nd.host_name
            node.host_group_id = group_id
            node.host_group_name = group_name
            node.icon = icon
            node.metrics = metrics
            node.triggers = triggers
            node.pos_x = nd.pos_x
            node.pos_y = nd.pos_y
            node.width = nd.width
            node.height = nd.height
            node.style = nd.style
            node.score_enabled = nd.score_enabled
            node.propagate_enabled = nd.propagate_enabled
            node.weight = nd.weight
            id_map[nd.id] = nd.id
        else:
            node = BizNode(chain_id=chain_id, name=nd.name,
                           target_type=target_type,
                           host_id=nd.host_id, host_name=nd.host_name,
                           host_group_id=group_id, host_group_name=group_name,
                           icon=icon,
                           metrics=metrics, triggers=triggers,
                           pos_x=nd.pos_x, pos_y=nd.pos_y,
                           width=nd.width, height=nd.height, style=nd.style,
                           score_enabled=nd.score_enabled,
                           propagate_enabled=nd.propagate_enabled,
                           weight=nd.weight)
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
        raise HTTPException(status_code=400, detail="引用了不存在的节点，请刷新后重试")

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
            item_links = _validate_item_links(ed.item_links, nodes_by_id[src], nodes_by_id[tgt])
        except HTTPException:
            db.rollback()
            raise
        if ed.id is not None and ed.id > 0:
            edge = old_edges.get(ed.id)
            if edge is None:
                db.rollback()
                raise HTTPException(status_code=400, detail="依赖边不存在或已失效，请刷新后重试")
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

    cycle = detect_cycle([{"id": i} for i in keep_nodes], edge_dicts)
    if cycle:
        db.rollback()
        raise HTTPException(status_code=400, detail="依赖关系存在环: 节点依赖不能形成闭环")

    chain.version = int(chain.version or 1) + 1
    db.commit()
    db.refresh(chain)
    from app.services.audit_service import audit
    audit(db, "biz_chain_save", user.sub, str(chain_id),
          f"name={chain.name} version={chain.version}", commit=True)
    # 定义变更后立即清空实时状态缓存，避免随后的 /status 读到变更前结果。
    cs.invalidate_live_signals_cache()
    nodes = db.query(BizNode).filter(BizNode.chain_id == chain_id).order_by(BizNode.id).all()
    edges = db.query(BizEdge).filter(BizEdge.chain_id == chain_id).order_by(BizEdge.id).all()
    status_error: str | None = None
    if with_status:
        live, status_error = await _live_signals_detailed(nodes, force=True)
        status, node_states = _compute_chain(db, chain, nodes, live, edges)
    else:
        status, node_states = _compute_chain(db, chain, nodes, live_signals={}, edges=edges)
    return _detail_out(db, chain, nodes, node_states, status, edges,
                       status_error=status_error)


@router.delete("/chains/{chain_id}")
async def delete_chain(
    chain_id: int,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """删除链（显式级联删节点/边，不依赖 DB 外键行为）。"""
    chain = _get_chain_or_404(db, chain_id)
    chain_name = chain.name
    db.query(BizEdge).filter(BizEdge.chain_id == chain_id).delete(synchronize_session=False)
    db.query(BizNode).filter(BizNode.chain_id == chain_id).delete(synchronize_session=False)
    db.delete(chain)
    db.commit()
    from app.services.audit_service import audit
    audit(db, "biz_chain_delete", user.sub, str(chain_id), f"name={chain_name}", commit=True)
    cs.invalidate_live_signals_cache()
    return {"ok": True}


@router.get("/chains/{chain_id}/status")
async def get_chain_status(
    chain_id: int,
    force: bool = False,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """轻量状态刷新（画布轮询用）：链状态 + 每节点状态。

    force=true 跳过短 TTL 缓存（手动刷新/保存后）；普通轮询复用缓存。
    """
    chain = _get_chain_or_404(db, chain_id)
    nodes = db.query(BizNode).filter(BizNode.chain_id == chain_id).order_by(BizNode.id).all()
    edges = db.query(BizEdge).filter(BizEdge.chain_id == chain_id).order_by(BizEdge.id).all()
    live, status_error = await _live_signals_detailed(nodes, force=force)
    status, node_states = _compute_chain(db, chain, nodes, live, edges)
    return {**status, "nodes": node_states, "status_error": status_error}


@router.get("/host-items")
async def host_items(
    host_id: int,
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """主机监控项清单（节点指标选择器用）：从 Zabbix item.get 拉取。"""
    try:
        async with await get_zabbix_client(user) as client:
            items = await ItemService(client).get_by_host(host_id)
    except HTTPException:
        raise   # 凭据不可用已是 502，原样透传（勿包成 401 触发前端退登）
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Zabbix 监控项拉取失败: {e}")
    return [{"itemid": i.get("itemid"), "key_": i.get("key_", ""), "name": i.get("name", ""),
             "units": i.get("units", ""), "lastvalue": i.get("lastvalue", "")} for i in items]


@router.get("/host-triggers")
async def host_triggers(
    host_id: int,
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """主机触发器清单（节点健康状态选择器用）：从 Zabbix trigger.get 拉取。"""
    try:
        async with await get_zabbix_client(user) as client:
            triggers = await TriggerService(client).get_by_host(host_id)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Zabbix 触发器拉取失败: {e}")
    out = []
    for t in triggers or []:
        raw_items = t.get("items") or []
        itemids = [str(i.get("itemid")) for i in raw_items
                   if isinstance(i, dict) and i.get("itemid") is not None]
        try:
            priority = int(t.get("priority") or 0)
        except (TypeError, ValueError):
            priority = 0
        description = str(t.get("description") or "")
        item_keys = normalize_item_keys(
            [i.get("key_") for i in raw_items if isinstance(i, dict)])
        out.append({
            "triggerid": str(t.get("triggerid") or ""),
            "description": description,
            "priority": priority,
            "value": str(t.get("value") or "0"),
            "itemids": itemids,
            "item_keys": item_keys,
            "signature": trigger_signature_token(description, item_keys),
        })
    return out


# ─── 业务画布自定义图标库（全局共享） ──────────────────────

@router.get("/icons", response_model=list[BizIconOut])
def list_biz_icons(
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
):
    """自定义图标元数据列表（不返回二进制内容）。"""
    rows = db.query(BizIcon).order_by(BizIcon.id.desc()).all()
    return [_icon_out(r) for r in rows]


@router.post("/icons", response_model=BizIconOut, status_code=201)
async def upload_biz_icon(
    file: UploadFile = File(...),
    name: str = Form(""),
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """上传全局共享自定义图标（PNG/JPG/GIF/WebP/SVG，<=200KB）。"""
    from app.routers.settings.core import LOGO_ALLOWED_TYPES, LOGO_MAX_BYTES, _validate_logo_bytes
    content_type = (file.content_type or "").lower()
    if content_type not in LOGO_ALLOWED_TYPES:
        raise HTTPException(status_code=400, detail="不支持的图片格式，仅支持 PNG/JPG/GIF/WebP/SVG")
    raw = await file.read(LOGO_MAX_BYTES + 1)
    if len(raw) > LOGO_MAX_BYTES:
        raise HTTPException(status_code=400, detail="图片过大，请控制在 200KB 以内")
    _validate_logo_bytes(content_type, raw)
    clean_name = (name or "").strip()[:100] or (file.filename or "自定义图标")[:100]
    row = BizIcon(name=clean_name, mime=content_type, size=len(raw), data=raw,
                  created_by=user.sub)
    db.add(row)
    db.commit()
    db.refresh(row)
    from app.services.audit_service import audit
    audit(db, "biz_icon_upload", user.sub, str(row.id), f"name={row.name}", commit=True)
    return _icon_out(row)


@router.get("/icons/{icon_id}/image")
def get_biz_icon_image(icon_id: int, db: Session = Depends(get_db)):
    """公开读取自定义图标图片（供画布 SVG <image> 直接加载）。"""
    row = db.get(BizIcon, icon_id)
    if row is None:
        raise HTTPException(status_code=404, detail="图标不存在")
    return Response(
        content=row.data,
        media_type=row.mime,
        headers={
            "Cache-Control": "public, max-age=31536000, immutable",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'",
        },
    )


@router.delete("/icons/{icon_id}")
def delete_biz_icon(
    icon_id: int,
    db: Session = Depends(get_db),
    user: TokenPayload = Depends(get_current_user),
    _r: TokenPayload = Depends(require_role("operator")),
):
    """删除自定义图标；仍被业务节点引用时拒绝删除。"""
    row = db.get(BizIcon, icon_id)
    if row is None:
        raise HTTPException(status_code=404, detail="图标不存在")
    ref = f"custom:{icon_id}"
    used = db.query(BizNode).filter(BizNode.icon == ref).first()
    if used is not None:
        raise HTTPException(status_code=409, detail="图标正在被业务节点使用，无法删除")
    row_name = row.name
    db.delete(row)
    db.commit()
    from app.services.audit_service import audit
    audit(db, "biz_icon_delete", user.sub, str(icon_id), f"name={row_name}", commit=True)
    return {"ok": True}
