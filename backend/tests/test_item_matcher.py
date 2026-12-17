"""item_matcher 单元测试：key 解析 / 四种匹配模式 / 实例提取 / pfree 归一 / 去重"""

from app.services.item_matcher import (
    parse_key,
    extract_instance,
    classify_item_key,
    normalize_value,
    resolve_matches,
)


def _item(key, name="", lastvalue="1", units="%"):
    return {"itemid": "100", "key_": key, "name": name, "lastvalue": lastvalue, "units": units}


# ─── parse_key ──────────────────────────────────────────

def test_parse_key_simple():
    assert parse_key("vfs.fs.size[/u02,pused]") == ("vfs.fs.size", ["/u02", "pused"])


def test_parse_key_no_params():
    assert parse_key("system.uptime") == ("system.uptime", [])


def test_parse_key_vmware_macros():
    name, params = parse_key("vmware.vm.vfs.fs.size[{$VMWARE.URL},{$VMWARE.VM.UUID},C:\\,pfree]")
    assert name == "vmware.vm.vfs.fs.size"
    assert params == ["{$VMWARE.URL}", "{$VMWARE.VM.UUID}", "C:\\", "pfree"]


def test_parse_key_quoted_param_with_comma():
    name, params = parse_key('vfs.fs.size["/data,old",pused]')
    assert params == ["/data,old", "pused"]


# ─── classify_item_key ─────────────────────────────────

def test_classify():
    assert classify_item_key("") == "empty"
    assert classify_item_key("   ") == "empty"
    assert classify_item_key("vfs.fs.size") == "keyword"
    assert classify_item_key("vfs.fs.size[/u02,pused]") == "exact"
    assert classify_item_key("vmware.vm.vfs.fs.size[*,*,C:\\,*]") == "wildcard"


# ─── extract_instance ──────────────────────────────────

def test_extract_instance_linux():
    inst, mode = extract_instance("vfs.fs.size[/u02,pused]", "disk_usage")
    assert inst == "/u02" and mode == "pused"


def test_extract_instance_vmware_pfree():
    inst, mode = extract_instance(
        "vmware.vm.vfs.fs.size[{$VMWARE.URL},{$VMWARE.VM.UUID},C:\\,pfree]", "disk_usage")
    assert inst == "C:\\" and mode == "pfree"


def test_extract_instance_net_no_mode():
    inst, mode = extract_instance("net.if.in[eth0]", "network_in")
    assert inst == "eth0" and mode == ""


def test_extract_instance_macro_fallback_to_name():
    inst, _ = extract_instance(
        "vmware.vm.vfs.fs.size[{$VMWARE.URL},{$VMWARE.VM.UUID}]", "disk_usage",
        item_name="Filesystem C:")
    assert inst == "Filesystem C:"


def test_extract_instance_disk_io_rw_label():
    inst, mode = extract_instance("vfs.dev.read[sda,bps]", "disk_io")
    assert inst == "sda 读" and mode == "bps"
    inst, _ = extract_instance("vfs.dev.write[sda,bps]", "disk_io")
    assert inst == "sda 写"


def test_extract_instance_numeric_fallback_to_name():
    """SNMP ifIndex 纯数字实例应回退到 item_name"""
    inst, mode = extract_instance(
        "net.if.in[4000]", "network_in",
        item_name="Incoming traffic on interface GigabitEthernet0/1")
    assert inst == "Incoming traffic on interface GigabitEthernet0/1" and mode == ""

    inst, mode = extract_instance(
        "net.if.out[4001]", "network_out",
        item_name="Outgoing traffic on interface TenGigabitEthernet1/0/1")
    assert inst == "Outgoing traffic on interface TenGigabitEthernet1/0/1" and mode == ""


# ─── normalize_value ───────────────────────────────────

def test_normalize_pfree():
    assert normalize_value("disk_usage", "pfree", 20.5) == 79.5
    assert normalize_value("disk_usage", "pused", 79.5) == 79.5
    assert normalize_value("network_in", "bytes", 123.0) == 123.0
    assert normalize_value("disk_usage", "pfree", None) is None


# ─── resolve_matches：精确 ─────────────────────────────

ITEMS = [
    _item("vfs.fs.size[/,pused]", "Root pused", "35"),
    _item("vfs.fs.size[/u02,pused]", "u02 pused", "80"),
    _item("vfs.fs.size[/u02,pfree]", "u02 pfree", "20"),
    _item("vfs.fs.size[/u02,total]", "u02 total", "500"),
    _item("vmware.vm.vfs.fs.size[{$VMWARE.URL},{$VMWARE.VM.UUID},C:\\,pfree]", "C pfree", "40"),
    _item("net.if.in[eth0,bytes]", "eth0 in", "1000"),
    _item("net.if.in[eth1]", "eth1 in", "2000"),
    _item("net.if.in[eth0,errors]", "eth0 err", "0"),
    _item("system.cpu.util[,user]", "cpu", "5"),
]


def test_exact_match():
    mode, matches = resolve_matches("disk_usage", "vfs.fs.size[/u02,pused]", ITEMS)
    assert mode == "exact" and len(matches) == 1
    assert matches[0]["instance"] == "/u02"


def test_exact_match_vmware_full_key():
    key = "vmware.vm.vfs.fs.size[{$VMWARE.URL},{$VMWARE.VM.UUID},C:\\,pfree]"
    mode, matches = resolve_matches("disk_usage", key, ITEMS)
    assert mode == "exact" and len(matches) == 1
    assert matches[0]["instance"] == "C:\\" and matches[0]["mode"] == "pfree"


def test_exact_miss():
    _, matches = resolve_matches("disk_usage", "vfs.fs.size[/nope,pused]", ITEMS)
    assert matches == []


# ─── resolve_matches：关键字模糊 ───────────────────────

def test_keyword_disk_usage_covers_linux_and_vmware():
    mode, matches = resolve_matches("disk_usage", "vfs.fs.size", ITEMS)
    assert mode == "keyword"
    insts = {m["instance"] for m in matches}
    # /、/u02、C:\ 三个实例；u02 的 pused/pfree 去重后保留 pused；total 被过滤
    assert insts == {"/", "/u02", "C:\\"}
    u02 = next(m for m in matches if m["instance"] == "/u02")
    assert u02["mode"] == "pused"


# ─── resolve_matches：通配符 ───────────────────────────

def test_wildcard_vmware_skip_macros():
    mode, matches = resolve_matches(
        "disk_usage", "vmware.vm.vfs.fs.size[*,*,C:\\,*]", ITEMS)
    assert mode == "wildcard" and len(matches) == 1
    assert matches[0]["instance"] == "C:\\"


def test_wildcard_param_count_must_match():
    _, matches = resolve_matches("disk_usage", "vfs.fs.size[*]", ITEMS)
    assert matches == []


# ─── resolve_matches：留空自动发现 ─────────────────────

def test_discover_disk_usage():
    mode, matches = resolve_matches("disk_usage", "", ITEMS)
    assert mode == "discover"
    assert {m["instance"] for m in matches} == {"/", "/u02", "C:\\"}


def test_discover_disk_usage_agent2_dependent():
    items = ITEMS + [
        _item("vfs.fs.dependent.size[/data,pused]", "data pused", "66"),
        _item("vfs.fs.dependent.size[/data,total]", "data total", "500"),
        _item("vfs.fs.dependent.inode[/data,pfree]", "data inode", "99"),
    ]
    _, matches = resolve_matches("disk_usage", "", items)
    insts = {m["instance"] for m in matches}
    # agent2 dependent.size 纳入；total 与 inode 排除
    assert "/data" in insts
    data = next(m for m in matches if m["instance"] == "/data")
    assert data["item"]["key_"] == "vfs.fs.dependent.size[/data,pused]"
    # pfree 实例保留 mode 供归一
    c = next(m for m in matches if m["instance"] == "C:\\")
    assert c["mode"] == "pfree"


def test_discover_network_in_default_bytes_and_no_errors():
    mode, matches = resolve_matches("network_in", "", ITEMS)
    assert mode == "discover"
    insts = {m["instance"] for m in matches}
    # eth0（bytes）与 eth1（缺省 mode）命中；eth0 errors 被排除
    assert insts == {"eth0", "eth1"}


def test_default_single_type():
    mode, matches = resolve_matches(
        "cpu_usage", "", ITEMS, default_keys=["system.cpu.util[,user]"])
    assert mode == "default" and len(matches) == 1
    assert matches[0]["instance"] == ""


# ─── wildcard 多实例 / 稳定排序回归 ──────────────────────

def test_wildcard_multi_instance_filters_dedups_and_sorts():
    items = [
        _item("vfs.fs.size[/data,pfree]", "data free"),
        _item("vfs.fs.size[/data,pused]", "data used"),
        _item("vfs.fs.size[/data,used]", "data bytes"),
        _item("vfs.fs.size[/root,pfree]", "root free"),
    ]
    mode, matched = resolve_matches("disk_usage", "vfs.fs.size[*,*]", items)
    assert mode == "wildcard"
    # 过滤非目标 mode(used)、同实例 pused 优先于 pfree、按实例稳定排序
    assert [(m["instance"], m["mode"]) for m in matched] == [
        ("/data", "pused"), ("/root", "pfree")]
    assert all(m["multi"] is True for m in matched)
    assert matched[0]["item"]["key_"] == "vfs.fs.size[/data,pused]"


def test_wildcard_multi_instance_truncates_after_filtering():
    import app.services.item_matcher as im
    items = []
    for i in range(im.MAX_FANOUT + 10):
        items.append(_item(f"vfs.fs.size[/mnt/{i:02d},pused]", f"fs {i}"))
        items.append(_item(f"vfs.fs.size[/mnt/{i:02d},free]", f"fs {i} free"))
    _, matched = resolve_matches("disk_usage", "vfs.fs.size[*,*]", items)
    assert len(matched) == im.MAX_FANOUT
    assert all(m["mode"] == "pused" for m in matched)
    assert [m["instance"] for m in matched] == [
        f"/mnt/{i:02d}" for i in range(im.MAX_FANOUT)]


def test_wildcard_non_multi_instance_stable_sort_and_multi_flag():
    items = [
        _item("net.if.out[eth1]", "out1"),
        _item("net.if.in[eth0]", "in0"),
        _item("net.if.in[eth1]", "in1"),
        _item("net.if.out[eth0]", "out0"),
    ]
    mode, matched = resolve_matches("custom_item", "net.if.*[eth*]", items)
    assert mode == "wildcard"
    assert [(m["instance"], m["item"]["key_"]) for m in matched] == [
        ("eth0", "net.if.in[eth0]"),
        ("eth0", "net.if.out[eth0]"),
        ("eth1", "net.if.in[eth1]"),
        ("eth1", "net.if.out[eth1]"),
    ]
    assert all(m["multi"] is True for m in matched)
