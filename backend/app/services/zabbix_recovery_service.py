"""Zabbix 已恢复事件历史同步（只读镜像），支持超过 7 天历史查询。"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.config import settings
from app.models.models import ZabbixRecoveryEvent, ZabbixSyncState

logger = logging.getLogger(__name__)

CHUNK_SECONDS = 7 * 86400
FETCH_LIMIT = 1000
PROBLEM_LIMIT = 5000
LEASE_SECONDS = 600


def _get_state(db: Session) -> ZabbixSyncState:
    state = db.get(ZabbixSyncState, 1)
    if state is None:
        state = ZabbixSyncState(id=1, cursor_clock=0, backfill_done=False, status="idle")
        db.add(state)
        db.flush()
    return state


def serialize_state(state: ZabbixSyncState, total: int | None = None) -> dict:
    return {
        "cursor_clock": state.cursor_clock or 0,
        "backfill_done": bool(state.backfill_done),
        "status": state.status or "idle",
        "last_error": state.last_error or "",
        "last_synced_at": state.last_synced_at.strftime("%Y-%m-%d %H:%M:%S") if state.last_synced_at else "",
        "total_events": total,
    }


async def sync_recovery_history(
    db: Session,
    client=None,
    user=None,
    now_ts: int | None = None,
    force_full: bool = False,
    chunk_seconds: int = CHUNK_SECONDS,
) -> dict:
    """同步 Zabbix 恢复事件到本地镜像。

    - 首次（或 force_full）：从 backfill 天数前按 7 天分片循环回溯；
    - 之后：从上一次 cursor - overlap 增量拉取，唯一键去重；
    - 游标仅在全部窗口成功提交后推进；失败保留旧游标并记录错误。
    """
    now = int(now_ts if now_ts is not None else time.time())
    state = _get_state(db)
    now_dt = datetime.now()
    if state.lease_until and state.lease_until > now_dt and state.status == "syncing":
        return {"skipped": True, **serialize_state(state)}
    state.status = "syncing"
    state.lease_until = now_dt + timedelta(seconds=LEASE_SECONDS)
    db.commit()

    owns_client = False
    try:
        if client is None:
            from app.routers.auth import get_zabbix_client
            client = await get_zabbix_client(user)
            owns_client = True

        if force_full or not state.backfill_done:
            start = max(0, now - int(settings.ZABBIX_RECOVERY_BACKFILL_DAYS) * 86400)
            end = now
            cursor = start
            while cursor < end:
                window_end = min(end, cursor + max(3600, int(chunk_seconds)))
                await _sync_window(db, client, cursor, window_end)
                cursor = window_end
        else:
            overlap = max(0, int(settings.ZABBIX_RECOVERY_OVERLAP_SECONDS))
            start = max(0, int(state.cursor_clock or 0) - overlap)
            if start < now:
                await _sync_window(db, client, start, now)

        state = _get_state(db)
        state.cursor_clock = now
        state.backfill_done = True
        state.status = "idle"
        state.last_error = None
        state.last_synced_at = datetime.now()
        state.lease_until = None
        db.commit()
        total = db.query(ZabbixRecoveryEvent).count()
        return {"skipped": False, "synced": True, **serialize_state(state, total)}
    except Exception as e:
        db.rollback()
        try:
            st = _get_state(db)
            st.status = "error"
            st.last_error = (str(e) or type(e).__name__)[:2000]
            st.lease_until = None
            db.commit()
        except Exception:
            db.rollback()
        logger.warning("Zabbix 恢复历史同步失败: %s", e)
        raise
    finally:
        if owns_client and client is not None and getattr(client, "_client", None):
            try:
                await client._client.aclose()
            except Exception:
                pass


async def _sync_window(db: Session, client, start: int, end: int) -> int:
    """同步 [start, end] 窗口内的恢复事件，提交后返回入库数量。"""
    recoveries: list[dict] = []
    cursor = start
    while cursor <= end:
        params = {
            "output": ["eventid", "objectid", "clock", "name", "suppressed"],
            "source": 0,
            "object": 0,
            "value": 0,
            "time_from": cursor,
            "time_till": end,
            "sortfield": ["clock", "eventid"],
            "sortorder": "ASC",
            "limit": FETCH_LIMIT,
        }
        batch = await client.call("event.get", params) or []
        batch = [r for r in batch if str(r.get("suppressed", "0")).lower() not in ("1", "true")]
        recoveries.extend(batch)
        if len(batch) < FETCH_LIMIT:
            break
        last_clock = int(batch[-1].get("clock", 0) or 0)
        if last_clock < cursor:
            break
        cursor = last_clock + 1
    if not recoveries:
        db.commit()
        return 0

    # 去重（同一恢复事件可能因分页/重叠被取到两次）
    by_rid: dict[str, dict] = {}
    for r in recoveries:
        rid = str(r.get("eventid") or "")
        if rid:
            by_rid[rid] = r
    recoveries = list(by_rid.values())

    trigger_ids = sorted({str(r.get("objectid")) for r in recoveries if r.get("objectid")})
    lookback = max(0, int(settings.ZABBIX_RECOVERY_PROBLEM_LOOKBACK_DAYS)) * 86400
    problem_by_recovery: dict[str, dict] = {}
    if trigger_ids:
        p_params = {
            "output": [
                "eventid", "objectid", "clock", "name", "severity",
                "acknowledged", "r_eventid", "suppressed", "cause_eventid",
            ],
            "source": 0,
            "object": 0,
            "value": 1,
            "objectids": trigger_ids,
            "time_from": max(0, start - lookback),
            "time_till": end,
            "sortfield": ["clock", "eventid"],
            "sortorder": "ASC",
            "limit": PROBLEM_LIMIT,
        }
        problems = await client.call("event.get", p_params) or []
        if len(problems) >= PROBLEM_LIMIT:
            logger.warning("Zabbix 恢复同步问题事件达到上限 %d，部分恢复事件可能无法匹配时长", PROBLEM_LIMIT)
        for p in problems:
            rid = str(p.get("r_eventid", "0"))
            if rid in ("", "0", "None"):
                continue
            if str(p.get("suppressed", "0")).lower() in ("1", "true"):
                continue
            if str(p.get("cause_eventid", "0")) not in ("", "0", "None"):
                continue
            problem_by_recovery[rid] = p

    hosts_by_trigger, groups_by_trigger = await _fetch_hosts_and_groups(client, trigger_ids)
    now_dt = datetime.now()
    written = 0
    existing_rows = {
        row.recovery_eventid: row
        for row in db.query(ZabbixRecoveryEvent).filter(
            ZabbixRecoveryEvent.recovery_eventid.in_(list(by_rid.keys()))
        ).all()
    } if by_rid else {}
    for rid, r in by_rid.items():
        p = problem_by_recovery.get(rid)
        triggerid = str(r.get("objectid") or (p or {}).get("objectid") or "")
        r_clock = int(r.get("clock", 0) or 0)
        p_clock = int(p.get("clock", 0) or 0) if p and p.get("clock") else None
        duration = max(0, r_clock - p_clock) if p_clock is not None else None
        severity = int((p or {}).get("severity", 0) or 0)
        row = existing_rows.get(rid)
        if row is None:
            row = ZabbixRecoveryEvent(recovery_eventid=rid)
            db.add(row)
        row.problem_eventid = str(p.get("eventid")) if p and p.get("eventid") else None
        row.triggerid = triggerid[:40]
        row.name = (r.get("name") or (p or {}).get("name") or "")[:500]
        row.severity = severity
        row.problem_clock = p_clock
        row.recovery_clock = r_clock
        row.duration_seconds = duration
        row.acknowledged = bool(int((p or {}).get("acknowledged", 0) or 0))
        row.hosts = hosts_by_trigger.get(triggerid, [])
        row.host_group_ids = groups_by_trigger.get(triggerid, [])
        row.synced_at = now_dt
        written += 1
    db.commit()
    return written


async def _fetch_hosts_and_groups(client, trigger_ids: list[str]) -> tuple[dict[str, list], dict[str, list]]:
    """查询触发器主机与主机组快照；查询失败降级为空（不阻断恢复历史入库）。"""
    hosts_by_trigger: dict[str, list] = {}
    if not trigger_ids:
        return hosts_by_trigger, {}
    try:
        triggers = await client.call("trigger.get", {
            "triggerids": trigger_ids,
            "output": ["triggerid"],
            "selectHosts": ["hostid", "host", "name", "status"],
        }) or []
    except Exception as e:
        logger.warning("恢复历史查询触发器主机失败: %s", e)
        return hosts_by_trigger, {}
    host_ids: set[str] = set()
    for t in triggers:
        tid = str(t.get("triggerid") or "")
        hosts = [
            {"hostid": h.get("hostid"), "name": h.get("name") or h.get("host") or ""}
            for h in (t.get("hosts") or [])
            if h.get("hostid") is not None
        ]
        hosts_by_trigger[tid] = hosts
        host_ids.update(str(h["hostid"]) for h in hosts)

    groups_by_host: dict[str, list] = {}
    if host_ids:
        try:
            hosts = await client.call("host.get", {
                "hostids": sorted(host_ids),
                "output": ["hostid"],
                "selectHostGroups": ["groupid", "name"],
            }) or []
            for h in hosts:
                groups_by_host[str(h.get("hostid"))] = [
                    str(g.get("groupid")) for g in (h.get("hostgroups") or []) if g.get("groupid") is not None
                ]
        except Exception as e:
            logger.warning("恢复历史查询主机组失败: %s", e)

    groups_by_trigger: dict[str, list] = {}
    for tid, hosts in hosts_by_trigger.items():
        gids: list[str] = []
        for h in hosts:
            for gid in groups_by_host.get(str(h.get("hostid")), []):
                if gid not in gids:
                    gids.append(gid)
        groups_by_trigger[tid] = gids
    return hosts_by_trigger, groups_by_trigger


def ensure_state_dict(db: Session) -> dict:
    from sqlalchemy.exc import IntegrityError
    try:
        state = _get_state(db)
        db.commit()
    except IntegrityError:
        # 首次并发请求同时创建状态行：回滚后读取已存在行
        db.rollback()
        state = _get_state(db)
    total = db.query(ZabbixRecoveryEvent).count()
    return serialize_state(state, total)
