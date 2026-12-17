"""监控项 Key 匹配器：统一支持四种匹配模式与多实例扇出

模板检查项的 item_key 输入支持：
1. 精确匹配：完整 key（含 "[" 且不含 "*"），如
   vfs.fs.size[/u02,pused]
   vmware.vm.vfs.fs.size[{$VMWARE.URL},{$VMWARE.VM.UUID},C:\\,pfree]
   → 与主机监控项 key 逐字比对，命中唯一一项。
2. 关键字模糊匹配：无 "[" 无 "*"，如 vfs.fs.size
   → 子串匹配该主机全部监控项 key，多实例类型再按 mode 白名单过滤去重。
3. 通配符匹配：含 "*"，如 vmware.vm.vfs.fs.size[*,*,C:\\,*]
   → key 名与参数逐段比对，"*" 段任意（宏参数无需照抄）。
4. 留空：多实例类型（磁盘使用率/磁盘IO/网卡）自动发现该主机全部实例；
   其他类型沿用内置默认 key + 回退候选。

实例标签提取规则：剔除末位 mode 参数后取最后一个参数（兼容
vfs.fs.size[<fs>,pused] 与 vmware.vm.vfs.fs.size[url,uuid,<fs>,pfree] 两种形态），
宏/空值/纯数字（SNMP ifIndex 等）回退到监控项名称。

pfree（剩余百分比）自动归一为使用率（100 - 值），保证阈值方向一致。
"""

from __future__ import annotations

import re

# 单个检查项扇出实例数上限（防失控）
MAX_FANOUT = 30

# 多实例类型规格
#   key_names:    key 名（"[" 前部分）后缀匹配，兼容 vmware.vm. 前缀
#   all_modes:    该指标族全部已知 mode（用于识别末位参数是否为 mode）
#   modes:        自动发现/模糊匹配接受的 mode
#   prefer:       同实例多 mode 并存时的优先序（去重用）
#   require_mode: 是否要求显式 mode（网卡 net.if.in[eth0] 缺省 bytes，可无 mode）
#   labels:       key 名 → 实例标签后缀（区分磁盘读/写）
MULTI_INSTANCE_SPECS: dict[str, dict] = {
    "disk_usage": {
        # vfs.fs.size：经典 agent / SNMP；vfs.fs.dependent.size：agent2 LLD 依赖项模板
        "key_names": ("vfs.fs.size", "vfs.fs.dependent.size"),
        "all_modes": ("free", "total", "used", "pused", "pfree"),
        "modes": ("pused", "pfree"),
        "prefer": ("pused", "pfree"),
        "require_mode": True,
    },
    "disk_io": {
        "key_names": ("vfs.dev.read", "vfs.dev.write"),
        "all_modes": ("sps", "ops", "bps"),
        "modes": ("bps", "ops", "sps"),
        "prefer": ("bps", "ops", "sps"),
        "require_mode": True,
        "labels": {"vfs.dev.read": "读", "vfs.dev.write": "写"},
    },
    "network_in": {
        "key_names": ("net.if.in",),
        "all_modes": ("bytes", "packets", "errors", "dropped",
                      "overruns", "frame", "compressed", "multicast", "bps", "pps"),
        "modes": ("bytes", "bps"),
        "prefer": ("bytes", "bps"),
        "require_mode": False,
    },
    "network_out": {
        "key_names": ("net.if.out",),
        "all_modes": ("bytes", "packets", "errors", "dropped",
                      "collisions", "carrier", "compressed", "bps", "pps"),
        "modes": ("bytes", "bps"),
        "prefer": ("bytes", "bps"),
        "require_mode": False,
    },
}

# 通用 mode 词表（无规格类型提取实例时剔除末位 mode 用）
_GENERIC_MODES = {
    "free", "total", "used", "pused", "pfree", "bytes", "packets",
    "errors", "dropped", "ops", "bps", "sps", "pps",
}


# ─── Zabbix key 解析 ────────────────────────────────────

def parse_key(key: str) -> tuple[str, list[str]]:
    """按 Zabbix key 语法解析为 (key名, 参数列表)。

    支持引号参数（"a,b"）与嵌套方括号数组（[a,b]），逗号只在顶层分隔。
    无参数 key（如 system.uptime）返回 (key, [])。
    """
    key = (key or "").strip()
    lb = key.find("[")
    if lb < 0 or not key.endswith("]"):
        return key, []
    name = key[:lb]
    body = key[lb + 1:-1]
    params: list[str] = []
    buf: list[str] = []
    depth = 0
    in_quote = False
    i = 0
    while i < len(body):
        ch = body[i]
        if in_quote:
            if ch == "\\" and i + 1 < len(body) and body[i + 1] == '"':
                buf.append('"')
                i += 2
                continue
            if ch == '"':
                in_quote = False
            else:
                buf.append(ch)
            i += 1
            continue
        if ch == '"':
            in_quote = True
        elif ch == "[":
            depth += 1
            buf.append(ch)
        elif ch == "]":
            depth -= 1
            buf.append(ch)
        elif ch == "," and depth == 0:
            params.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
        i += 1
    params.append("".join(buf).strip())
    return name, params


def _key_name_match(name: str, key_names: tuple[str, ...]) -> str | None:
    """key 名后缀匹配：vfs.fs.size 与 vmware.vm.vfs.fs.size 均命中 'vfs.fs.size'"""
    for kn in key_names:
        if name == kn or name.endswith("." + kn):
            return kn
    return None


def extract_instance(key: str, ctype: str = "", item_name: str = "") -> tuple[str, str]:
    """从 key 中提取 (实例标签, mode)。

    规则：剔除末位 mode 参数后取最后一个参数；宏（{$..}/{#..}）、
    空值或纯数字（SNMP ifIndex）回退到监控项名称。
    """
    spec = MULTI_INSTANCE_SPECS.get(ctype)
    name, params = parse_key(key)
    ps = [p for p in params]
    mode = ""
    mode_universe = set(spec["all_modes"]) if spec else _GENERIC_MODES
    if ps and ps[-1].lower() in mode_universe:
        mode = ps[-1].lower()
        ps = ps[:-1]
    inst = ps[-1] if ps else ""
    if inst.startswith("{$") or inst.startswith("{#") or not inst or inst.isdigit():
        inst = item_name or ""
    if spec and spec.get("labels"):
        kn = _key_name_match(name, spec["key_names"])
        label = (spec.get("labels") or {}).get(kn or "")
        if label and inst:
            inst = f"{inst} {label}"
    return inst, mode


def normalize_value(ctype: str, mode: str, raw: float | None) -> float | None:
    """数值归一：pfree（剩余%）→ 使用率%（100 - 值），保证阈值方向一致"""
    if raw is None:
        return None
    if ctype == "disk_usage" and mode == "pfree":
        return round(100 - raw, 4)
    return raw


# ─── 匹配模式判定与匹配 ─────────────────────────────────

def classify_item_key(item_key: str) -> str:
    """判定输入模式：exact / keyword / wildcard / empty"""
    k = (item_key or "").strip()
    if not k:
        return "empty"
    if "*" in k:
        return "wildcard"
    if "[" in k:
        return "exact"
    return "keyword"


def _wc_match(pattern: str, text: str) -> bool:
    """'*' 通配比对（仅 * 特殊，其余字符逐字匹配）"""
    return re.fullmatch(re.escape(pattern).replace(r"\*", ".*"), text) is not None


def _wildcard_key_match(pattern: str, key: str) -> bool:
    """按 Zabbix key 结构做通配比对：key 名与各参数逐段比对，参数个数须一致"""
    p_name, p_params = parse_key(pattern)
    k_name, k_params = parse_key(key)
    if not _wc_match(p_name, k_name):
        return False
    if len(p_params) != len(k_params):
        return False
    return all(_wc_match(pp, kp) for pp, kp in zip(p_params, k_params))


def _spec_filter(ctype: str, items: list[dict]) -> list[dict]:
    """按多实例规格过滤 items → 匹配列表 [{item, instance, mode}]"""
    spec = MULTI_INSTANCE_SPECS.get(ctype)
    if not spec:
        return []
    out = []
    for item in items:
        key = item.get("key_", "")
        name, params = parse_key(key)
        if not _key_name_match(name, spec["key_names"]):
            continue
        last = params[-1].lower() if params else ""
        if last in spec["all_modes"]:
            if last not in spec["modes"]:
                continue  # 同族但非目标 mode（如 net.if.in[eth0,errors]）
            mode = last
        else:
            if spec.get("require_mode"):
                continue  # 该指标必须显式 mode（如 vfs.fs.size[/] 返回字节数而非百分比）
            mode = ""
        inst, _ = extract_instance(key, ctype, item.get("name", ""))
        out.append({"item": item, "instance": inst, "mode": mode})
    return _dedup_prefer(out, spec.get("prefer") or ())


def _dedup_prefer(matches: list[dict], prefer: tuple[str, ...]) -> list[dict]:
    """同实例多 mode 并存时按 prefer 优先序去重（如 pused 优先于 pfree）"""
    order = {m: i for i, m in enumerate(prefer)}
    best: dict[str, dict] = {}
    for m in matches:
        k = m["instance"] or m["item"].get("key_", "")
        cur = best.get(k)
        if cur is None or order.get(m["mode"], 99) < order.get(cur["mode"], 99):
            best[k] = m
    return sorted(best.values(), key=lambda x: x["instance"])


def resolve_matches(
    ctype: str,
    item_key: str,
    items: list[dict],
    default_keys: list[str] | None = None,
) -> tuple[str, list[dict]]:
    """统一入口：根据 item_key 输入模式在主机 items 中解析匹配项。

    Returns:
        (mode, matches)
        mode: exact / keyword / wildcard / discover / default
        matches: [{item, instance, mode, multi}]，multi 表示是否多实例扇出
    """
    cls = classify_item_key(item_key)
    key_map = {it.get("key_", ""): it for it in items}

    if cls == "exact":
        it = key_map.get(item_key.strip())
        if not it:
            return "exact", []
        inst, mode = extract_instance(item_key.strip(), ctype, it.get("name", ""))
        # 精确 key 命中多实例族时也带实例标签便于展示；单实例类型不带
        if ctype not in MULTI_INSTANCE_SPECS:
            inst = ""
        return "exact", [{"item": it, "instance": inst, "mode": mode, "multi": False}]

    if cls == "keyword":
        kw = item_key.strip().lower()
        hits = [it for it in items if kw in it.get("key_", "").lower()]
        if ctype in MULTI_INSTANCE_SPECS:
            matched = _spec_filter(ctype, hits)
        else:
            matched = [{
                "item": it,
                "instance": extract_instance(it.get("key_", ""), ctype, it.get("name", ""))[0],
                "mode": "",
            } for it in hits]
        matched = matched[:MAX_FANOUT]
        for m in matched:
            m["multi"] = True
        return "keyword", matched

    if cls == "wildcard":
        pat = item_key.strip()
        hits = [it for it in items if _wildcard_key_match(pat, it.get("key_", ""))]
        if ctype in MULTI_INSTANCE_SPECS:
            matched = _spec_filter(ctype, hits)
        else:
            matched = []
            for it in hits:
                inst, mode = extract_instance(it.get("key_", ""), ctype, it.get("name", ""))
                matched.append({"item": it, "instance": inst, "mode": mode})
            matched.sort(key=lambda m: (m["instance"], m["item"].get("key_", "")))
        matched = matched[:MAX_FANOUT]
        for m in matched:
            m["multi"] = True
        return "wildcard", matched

    # cls == "empty"
    if ctype in MULTI_INSTANCE_SPECS:
        matched = _spec_filter(ctype, items)[:MAX_FANOUT]
        for m in matched:
            m["multi"] = True
        return "discover", matched
    # 非多实例类型：按默认候选 key 顺序取第一个命中
    for k in (default_keys or []):
        it = key_map.get(k)
        if it:
            return "default", [{"item": it, "instance": "", "mode": "", "multi": False}]
    return "default", []
