"""报告 Zabbix 告警与问题查询路由"""

import logging
import time
from typing import Dict, List, Set

from fastapi import APIRouter, Depends, HTTPException, Query

from app.routers.auth import TokenPayload, get_current_user, get_zabbix_client
from app.zabbix.client import EventService

logger = logging.getLogger(__name__)
router = APIRouter()


async def _build_zabbix_alerts(results, user: TokenPayload = None) -> list:
    """拉取与本次巡检主机相关的当前 Zabbix 告警（查看/导出/邮件报告三入口统一口径，D2）。

    方向B：凭据统一走系统设置，由 get_zabbix_client 解析（不再区分会话态）。
    """
    zabbix_alerts = []
    client = None
    try:
        host_ids = list(set(int(r.host_id) for r in results if r.host_id))
        if not host_ids:
            return zabbix_alerts
        client = await get_zabbix_client(user)
        evt = EventService(client)

        # 获取问题列表
        problems = await evt.get_problems(host_ids=host_ids, limit=50) or []

        # 通过 trigger.get 获取关联主机名（仅触发器问题，object=="0"）
        trigger_hosts: dict[str, str] = {}  # trigger_id -> host_name
        trigger_ids = list(set(
            str(p.get("objectid"))
            for p in problems
            if str(p.get("object", "")) == "0" and p.get("objectid")
        ))
        if trigger_ids:
            try:
                tparams = {
                    "output": ["triggerid"],
                    "triggerids": trigger_ids,
                    "selectHosts": ["hostid", "host", "name"],
                }
                triggers = await client.call("trigger.get", tparams) or []
                for t in triggers:
                    tid = str(t.get("triggerid", ""))
                    hosts = t.get("hosts") or []
                    if hosts:
                        trigger_hosts[tid] = hosts[0].get("name") or hosts[0].get("host") or str(hosts[0].get("hostid", ""))
            except Exception:
                pass

        for p in problems:
            tid = str(p.get("objectid", ""))
            za_host = trigger_hosts.get(tid, "—")
            try:
                za_clock = int(float(p.get("clock", 0) or 0))
            except (TypeError, ValueError):
                za_clock = 0
            try:
                za_ack = bool(int(p.get("acknowledged", 0) or 0))
            except (TypeError, ValueError):
                za_ack = False
            try:
                za_sev = int(p.get("severity", 0) or 0)
            except (TypeError, ValueError):
                za_sev = 0
            zabbix_alerts.append({
                "source": "zabbix",
                "name": p.get("name", ""),
                "severity": za_sev,
                "host_name": za_host,
                "clock": za_clock,
                "acknowledged": za_ack,
            })
    except Exception as e:
        logger.warning(f"获取 Zabbix 告警失败: {e}")
    finally:
        if client is not None and getattr(client, "_client", None):
            try:
                await client._client.aclose()
            except Exception as e:
                logger.warning(f"关闭 Zabbix 客户端失败: {e}")
    return zabbix_alerts


async def _fetch_zabbix_problems(client, groupids=None, limit: int = 100) -> List[dict]:
    """共享：拉取与 Zabbix 界面「活跃问题」同口径的问题，并回查主机名。

    过滤规则与 Zabbix Monitoring → Problems 一致：
    - 仅未恢复的问题（recent=False），排除已抑制问题（suppressed=False）；
    - 仅启用触发器（trigger.status=0）且位于监控主机（host.status=0）；
    - 排除事件关联产生的从属问题（cause_eventid != 0）；
    - groupids 传 list 时按「命中任一主机组」过滤（problem.get 原生支持）。

    注意：Zabbix 7.4 已移除 problem.get 的 selectHosts 参数（unexpected parameter），
    改用 trigger.get 按 objectid（触发器 ID，object=='0'）回查主机与状态。
    """
    # 先多取一些再过滤，避免禁用触发器/未监控主机的问题挤占 limit 配额。
    fetch_limit = max(limit, 500)
    params = {
        "output": [
            "eventid", "name", "severity", "clock", "acknowledged",
            "source", "object", "objectid", "suppressed", "r_eventid", "cause_eventid",
        ],
        "sortfield": "eventid",
        "sortorder": "DESC",
        "limit": fetch_limit,
        "source": 0,
        "object": 0,
        "suppressed": False,
        "recent": False,
    }
    if groupids:
        params["groupids"] = groupids if isinstance(groupids, list) else [groupids]
    problems = await client.call("problem.get", params)

    # Zabbix JSON 里的 object/objectid 可能是字符串或数字（如 object=0/objectid=123），
    # 统一转成字符串再比对，否则数字型响应会漏查主机名。
    trigger_ids = [
        str(p.get("objectid"))
        for p in (problems or [])
        if str(p.get("object", "")) == "0" and p.get("objectid")
    ]
    host_map: Dict[str, list] = {}
    if trigger_ids:
        triggers = await client.call(
            "trigger.get",
            {
                "triggerids": trigger_ids,
                "output": ["triggerid", "status"],
                "selectHosts": ["hostid", "host", "name", "status"],
            },
        )
        for t in (triggers or []):
            # status=0 表示触发器启用；只保留监控中的主机（status=0）。
            if str(t.get("status", "0")) != "0":
                host_map[str(t.get("triggerid"))] = []
                continue
            host_map[str(t.get("triggerid"))] = [
                h for h in (t.get("hosts") or [])
                if str(h.get("status", "0")) == "0"
            ]

    sev_map = {0: "未分类", 1: "信息", 2: "警告", 3: "一般严重", 4: "严重", 5: "灾难"}
    items = []
    for p in (problems or []):
        # 防御性二次校验：桩数据或旧版 API 可能未按服务端参数过滤。
        if str(p.get("source", "0")) != "0" or str(p.get("object", "0")) != "0":
            continue
        if str(p.get("suppressed", "0")).lower() in ("1", "true"):
            continue
        if str(p.get("r_eventid", "0")) not in ("", "0", "None"):
            continue
        if str(p.get("cause_eventid", "0")) not in ("", "0", "None"):
            continue
        hosts = host_map.get(str(p.get("objectid"))) or []
        if not hosts:
            continue
        items.append({
            "eventid": p.get("eventid"),
            "name": p.get("name", ""),
            "severity": int(p.get("severity", 0)),
            "severity_label": sev_map.get(int(p.get("severity", 0)), "未知"),
            "clock": int(p.get("clock", 0)),
            "acknowledged": bool(int(p.get("acknowledged", 0))),
            "hosts": [{"hostid": h.get("hostid"), "name": h.get("name") or h.get("host")} for h in hosts],
        })
        if len(items) >= limit:
            break
    return items


@router.get("/zabbix-problems")
async def get_zabbix_problems(
    host_group_ids: str = Query(None, description="按主机组过滤(逗号分隔多个ID)；不传则返回全局当前活跃问题"),
    limit: int = Query(100, le=500),
    user: TokenPayload = Depends(get_current_user),
):
    """只读：拉取 Zabbix 当前活跃问题（problem.get + selectHosts）。

    与巡检采集逻辑完全解耦，仅做展示用途；凭据由 get_zabbix_client
    统一从系统设置解析（API Token 优先，其次用户名/密码），与登录会话无关。
    """
    try:
        client = await get_zabbix_client(user)
    except HTTPException:
        raise   # 凭据不可用已是 502，原样透传（勿再包成 401 触发前端退登）
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"无法解析 Zabbix 凭据: {e}")
    try:
        gids = None
        if host_group_ids:
            try:
                gids = [int(x) for x in str(host_group_ids).split(",") if x.strip()]
            except ValueError:
                raise HTTPException(status_code=400, detail="host_group_ids 需为逗号分隔的数字 ID")
        items = await _fetch_zabbix_problems(client, groupids=gids, limit=limit)
    except HTTPException:
        raise
    except Exception as e:
        logger.warning("拉取 Zabbix 当前问题失败: %s", e)
        raise HTTPException(status_code=502, detail=f"Zabbix 问题拉取失败: {e}")
    finally:
        if client._client:
            await client._client.aclose()
    return {"total": len(items), "items": items}


async def _fetch_zabbix_resolved_problems(
    client,
    groupids=None,
    limit: int = 100,
    days: int = 7,
) -> List[dict]:
    """共享：拉取近期已恢复（已处理）的 Zabbix 触发器问题。

    Zabbix 7.4 的 problem.get 只保留当前活跃问题，历史恢复需从 event.get 获取：
    - 先查时间窗口内的恢复事件（value=0），排除已抑制事件；
    - 再按触发器和 eventid 匹配对应的问题事件（value=1，r_eventid == 恢复事件 eventid），
      取得发生时间、级别、确认状态；问题可能早于窗口开始，因此向前回看 90 天；
    - 与活跃问题保持同一过滤口径：启用触发器、监控主机、非从属事件；
    - 结果按恢复时间倒序，受 days 时间窗口和 limit 限制，避免拉取全量历史。
    """
    since = int(time.time()) - days * 86400
    fetch_limit = min(max(limit * 4, 500), 2000)
    recovery_params = {
        "output": ["eventid", "objectid", "clock", "name", "suppressed"],
        "source": 0,
        "object": 0,
        "value": 0,
        "time_from": since,
        "sortfield": "clock",
        "sortorder": "DESC",
        "limit": fetch_limit,
    }
    if groupids:
        recovery_params["groupids"] = groupids if isinstance(groupids, list) else [groupids]
    recoveries = await client.call("event.get", recovery_params)
    recoveries = [
        r for r in (recoveries or [])
        if str(r.get("suppressed", "0")).lower() not in ("1", "true")
    ]
    recoveries.sort(key=lambda r: int(r.get("clock", 0) or 0), reverse=True)
    if not recoveries:
        return []

    trigger_ids = sorted({
        str(r.get("objectid")) for r in recoveries if r.get("objectid")
    })
    problem_params = {
        "output": [
            "eventid", "objectid", "clock", "name", "severity", "acknowledged",
            "r_eventid", "suppressed", "cause_eventid",
        ],
        "source": 0,
        "object": 0,
        "value": 1,
        "objectids": trigger_ids,
        "time_from": since - 90 * 86400,
        "sortfield": "clock",
        "sortorder": "DESC",
        "limit": fetch_limit * 2,
    }
    if groupids:
        problem_params["groupids"] = groupids if isinstance(groupids, list) else [groupids]
    problem_events = await client.call("event.get", problem_params)
    problem_by_recovery: Dict[str, dict] = {}
    for p in (problem_events or []):
        rid = str(p.get("r_eventid", "0"))
        if rid in ("", "0", "None"):
            continue
        if str(p.get("suppressed", "0")).lower() in ("1", "true"):
            continue
        if str(p.get("cause_eventid", "0")) not in ("", "0", "None"):
            continue
        problem_by_recovery[rid] = p

    matched = []
    for r in recoveries:
        p = problem_by_recovery.get(str(r.get("eventid")))
        if p:
            matched.append((r, p))
    if not matched:
        return []

    matched_trigger_ids = sorted({
        str(p.get("objectid")) for _, p in matched if p.get("objectid")
    })
    triggers = await client.call(
        "trigger.get",
        {
            "triggerids": matched_trigger_ids,
            "output": ["triggerid", "status"],
            "selectHosts": ["hostid", "host", "name", "status"],
        },
    )
    host_map: Dict[str, list] = {}
    for t in (triggers or []):
        if str(t.get("status", "0")) != "0":
            host_map[str(t.get("triggerid"))] = []
            continue
        host_map[str(t.get("triggerid"))] = [
            h for h in (t.get("hosts") or [])
            if str(h.get("status", "0")) == "0"
        ]

    sev_map = {0: "未分类", 1: "信息", 2: "警告", 3: "一般严重", 4: "严重", 5: "灾难"}
    items = []
    for r, p in matched:
        hosts = host_map.get(str(p.get("objectid"))) or []
        if not hosts:
            continue
        clock = int(p.get("clock", 0) or 0)
        r_clock = int(r.get("clock", 0) or 0)
        severity = int(p.get("severity", 0) or 0)
        items.append({
            "eventid": p.get("eventid"),
            "recovery_eventid": r.get("eventid"),
            "name": p.get("name") or r.get("name") or "",
            "severity": severity,
            "severity_label": sev_map.get(severity, "未知"),
            "clock": clock,
            "r_clock": r_clock,
            "duration_seconds": max(0, r_clock - clock),
            "acknowledged": bool(int(p.get("acknowledged", 0) or 0)),
            "hosts": [{"hostid": h.get("hostid"), "name": h.get("name") or h.get("host")} for h in hosts],
        })
        if len(items) >= limit:
            break
    return items


@router.get("/zabbix-resolved-problems")
async def get_zabbix_resolved_problems(
    host_group_ids: str = Query(None, description="按主机组过滤(逗号分隔多个ID)；不传则返回全局已处理故障"),
    days: int = Query(7, ge=1, le=30, description="回看天数，默认近 7 天"),
    limit: int = Query(100, le=500),
    user: TokenPayload = Depends(get_current_user),
):
    """只读：拉取 Zabbix 近期已恢复（已处理）故障，独立于当前活跃问题。"""
    try:
        client = await get_zabbix_client(user)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"无法解析 Zabbix 凭据: {e}")
    try:
        gids = None
        if host_group_ids:
            try:
                gids = [int(x) for x in str(host_group_ids).split(",") if x.strip()]
            except ValueError:
                raise HTTPException(status_code=400, detail="host_group_ids 需为逗号分隔的数字 ID")
        items = await _fetch_zabbix_resolved_problems(client, groupids=gids, limit=limit, days=days)
    except HTTPException:
        raise
    except Exception as e:
        logger.warning("拉取 Zabbix 已处理故障失败: %s", e)
        raise HTTPException(status_code=502, detail=f"Zabbix 已处理故障拉取失败: {e}")
    finally:
        if client._client:
            await client._client.aclose()
    return {"total": len(items), "days": days, "items": items}


@router.get("/zabbix-problem-groups")
async def get_zabbix_problem_groups(
    user: TokenPayload = Depends(get_current_user),
):
    """只读：返回当前有活跃问题的主机组列表（含问题数），供前端下拉多选。

    仅统计存在未恢复问题的主机组，不展示「干净」的主机组，避免用户盲选。
    """
    try:
        client = await get_zabbix_client(user)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"无法解析 Zabbix 凭据: {e}")
    try:
        items = await _fetch_zabbix_problems(client, groupids=None, limit=1000)
        # 收集所有 hostid -> 主机组映射。
        # 注意：本环境 host.get 的 selectGroups 不返回数据，故改用
        # hostgroup.get 按 hostids 过滤 + selectHosts 反向构建主机->组关系（已验证可用）。
        host_ids: Set[str] = set()
        for it in items:
            for h in (it.get("hosts") or []):
                if h.get("hostid"):
                    host_ids.add(str(h.get("hostid")))
        host_to_groups: Dict[str, List[dict]] = {}
        if host_ids:
            groups = await client.call(
                "hostgroup.get",
                {"hostids": list(host_ids), "output": ["groupid", "name"], "selectHosts": ["hostid"]},
            )
            for g in (groups or []):
                for h in (g.get("hosts") or []):
                    hid = str(h.get("hostid"))
                    host_to_groups.setdefault(hid, []).append({"groupid": g.get("groupid"), "name": g.get("name")})
        group_meta: Dict[str, str] = {}
        for gs in host_to_groups.values():
            for g in gs:
                gid = str(g.get("groupid"))
                g["groupid"] = gid
                group_meta[gid] = g.get("name")
        # 聚合：问题所属主机所在的主机组均计入（同一问题可命中多个组）
        agg: Dict[str, dict] = {}
        for it in items:
            gids: Set[str] = set()
            for h in (it.get("hosts") or []):
                for g in host_to_groups.get(str(h.get("hostid")), []):
                    gids.add(str(g.get("groupid")))
            for gid in gids:
                if gid not in agg:
                    agg[gid] = {"groupid": gid, "name": group_meta.get(gid, gid), "problem_count": 0}
                agg[gid]["problem_count"] += 1
        result = sorted(agg.values(), key=lambda x: -x["problem_count"])
    except Exception as e:
        logger.warning("拉取 Zabbix 问题主机组失败: %s", e)
        raise HTTPException(status_code=502, detail=f"Zabbix 主机组拉取失败: {e}")
    finally:
        if client._client:
            await client._client.aclose()
    return {"total": len(result), "items": result}
