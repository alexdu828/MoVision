"""主机群组节点的共享规范化逻辑：目标类型、触发器签名、群组主机聚合。"""

from __future__ import annotations

import json

from app.services.biz_propagation import SEV_RANK

TARGET_HOST = "host"
TARGET_HOST_GROUP = "host_group"
TARGET_TYPES = {TARGET_HOST, TARGET_HOST_GROUP}

ABNORMAL_SEVERITIES = {"warning", "error", "critical"}


def is_group_node(node) -> bool:
    return (getattr(node, "target_type", None) or TARGET_HOST) == TARGET_HOST_GROUP


def normalize_item_keys(raw) -> list[str]:
    """规范化触发器关联监控项 key 列表（去空、去重、稳定排序）。"""
    if isinstance(raw, str):
        raw = [raw]
    out: list[str] = []
    for item in raw or []:
        key = str(item or "").strip()
        if key and key not in out:
            out.append(key)
    return out


def trigger_signature_token(description, item_keys=None) -> str:
    """群组触发器签名：description + 关联 item key 列表的稳定 JSON 标识。"""
    desc = str(description or "").strip()
    keys = sorted(normalize_item_keys(item_keys))
    return json.dumps([desc, keys], ensure_ascii=False, separators=(",", ":"))


def group_trigger_token(trigger: dict) -> str:
    """从已保存的群组触发器配置取签名标识。"""
    if not isinstance(trigger, dict):
        return ""
    saved = str(trigger.get("signature") or "").strip()
    if saved:
        return saved
    return trigger_signature_token(trigger.get("description"), trigger.get("item_keys"))


def group_trigger_item_keys(trigger: dict) -> set[str]:
    if not isinstance(trigger, dict):
        return set()
    return set(normalize_item_keys(trigger.get("item_keys")))


def group_worst(values) -> str:
    """群组聚合：取最严重状态；仅剩健康但存在缺失/未知时返回 unknown，不把缺数据当健康。"""
    vals = [str(v or "") for v in (values or [])]
    known = [v for v in vals if v in SEV_RANK]
    if not known:
        return "unknown"
    worst = max(known, key=lambda v: SEV_RANK[v])
    if worst == "healthy" and any(v not in SEV_RANK for v in vals):
        return "unknown"
    return worst


def host_severity_summary(host_triggers: dict[str, dict[str, str]], tokens: list[str]) -> dict[str, dict]:
    """按已选群组触发器签名汇总每台主机状态，并给出异常/未知主机名单。"""
    host_triggers = host_triggers or {}
    host_count = len(host_triggers)
    per_host: dict[str, dict] = {}
    abnormal_hosts: list[str] = []
    unknown_hosts: list[str] = []
    for hid, info in host_triggers.items():
        if not isinstance(info, dict):
            continue
        name = str(info.get("host_name") or hid)
        tmap = info.get("triggers") or {}
        values = [tmap.get(token, "unknown") for token in tokens]
        sev = group_worst(values)
        per_host[str(hid)] = {"host_name": name, "severity": sev}
        if sev in ABNORMAL_SEVERITIES:
            abnormal_hosts.append(name)
        elif sev not in SEV_RANK:
            unknown_hosts.append(name)
    return {
        "host_count": host_count,
        "per_host": per_host,
        "abnormal_hosts": sorted(abnormal_hosts),
        "unknown_hosts": sorted(unknown_hosts),
    }
