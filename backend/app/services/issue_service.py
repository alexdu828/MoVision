"""近期问题聚合服务 — 从 router 下沉的业务逻辑。

承载 get_recent_issues 的 DB 查询 / 去重 / Zabbix 告警拉取 / 合并排序 / AI 建议缓存，
返回 dict schema 与前端消费字段完全一致，使 routers/reports.py 仅做参数校验与响应封装。
"""

import logging
from datetime import datetime, timedelta
from typing import List

from app.config import settings
from app.models.models import InspectionResult, InspectionTask, InspectionSuggestion, SystemSetting


async def _resolve_zabbix_token(db, user) -> tuple:
    """解析 Zabbix 凭据（与 get_zabbix_client 同级回退）：会话态 > 系统设置 api_token > 用户名密码登录。

    后端重启/重部署后会话态（user.zabbix_token）会丢失，若直接用它拼 Bearer 会导致
    "Bearer None" 的静默失败。这里改为每次动态解析，保证重启后仍能拉到 Zabbix 告警。
    """
    from app.zabbix.client import ZabbixClient
    api_url = settings.ZABBIX_API_URL
    timeout = settings.ZABBIX_API_TIMEOUT
    url_row = db.query(SystemSetting).filter(SystemSetting.key == "zabbix_api_url").first()
    if url_row and url_row.value:
        api_url = url_row.value
    t = db.query(SystemSetting).filter(SystemSetting.key == "zabbix_api_timeout").first()
    if t and t.value:
        try:
            timeout = int(t.value)
        except ValueError:
            pass
    apitok = db.query(SystemSetting).filter(SystemSetting.key == "zabbix_api_token").first()
    uname = db.query(SystemSetting).filter(SystemSetting.key == "zabbix_username").first()
    pwd = db.query(SystemSetting).filter(SystemSetting.key == "zabbix_password").first()

    async def _token_valid(tok: str) -> bool:
        if not tok or not api_url:
            return False
        try:
            async with ZabbixClient(url=api_url, timeout=timeout) as client:
                client._auth_token = tok
                await client.call("host.get", {"output": ["hostid"], "limit": 1})
            return True
        except Exception:
            return False

    async def _login_userpass() -> str | None:
        if not (uname and uname.value and pwd is not None and pwd.value):
            return None
        try:
            async with ZabbixClient(url=api_url, timeout=timeout) as client:
                return await client.login(uname.value, pwd.value)
        except Exception:
            return None

    # 会话态优先（重启后会自动失效，进入下方回退）
    if user and getattr(user, "zabbix_token", None) and await _token_valid(user.zabbix_token):
        return user.zabbix_token, api_url
    if apitok and apitok.value and await _token_valid(apitok.value.strip()):
        return apitok.value.strip(), api_url
    tok = await _login_userpass()
    if tok:
        return tok, api_url
    return None, api_url
from app.routers.auth import TokenPayload

logger = logging.getLogger(__name__)


async def build_recent_issues(db, user: TokenPayload, limit: int) -> List[dict]:
    """获取近期巡检发现的问题详情（巡检阈值告警 + Zabbix 告警）。

    返回字段（与前端消费一致，12 字段向后兼容，仅新增 ai_suggestion）：
    id / severity / severity_label / description / host_name / check_name /
    current_value / task_name / task_id / alert_count / suggestion /
    suggestion_source / source / ai_suggestion
    """
    SEV_RANK = {"critical": 0, "error": 1, "warning": 2}

    # 1. 巡检阈值告警：7 天内按 (主机, 指标) 去重并统计真实出现频次
    time_from = datetime.now() - timedelta(days=7)
    results = db.query(InspectionResult).join(
        InspectionTask, InspectionResult.task_id == InspectionTask.id
    ).filter(
        InspectionTask.finished_at >= time_from,
        InspectionResult.severity.in_(["warning", "error", "critical"]),
    ).order_by(
        InspectionResult.id.desc(),
    ).limit(2000).all()  # 安全上限；频次统计在内存去重完成，避免 limit 截断导致计数失真

    seen: dict = {}
    for r in results:
        key = ("patrol", r.host_name, r.check_name)
        if key not in seen:
            seen[key] = {"row": r, "count": 1}
        else:
            seen[key]["count"] += 1
            # 代表行取严重度最高、其次 id 最大
            cur = seen[key]["row"]
            if (SEV_RANK.get(r.severity, 9) < SEV_RANK.get(cur.severity, 9)
                    or (SEV_RANK.get(r.severity, 9) == SEV_RANK.get(cur.severity, 9) and r.id > cur.id)):
                seen[key]["row"] = r

    severity_label = {"warning": "警告", "error": "错误", "critical": "严重"}
    issues = []
    for item in seen.values():
        r = item["row"]
        suggestion = ""
        if r.check_type in ("cpu_usage", "cpu_load"): suggestion = "检查进程负载，考虑扩容或优化代码"
        elif r.check_type in ("memory_usage", "memory_available"): suggestion = "排查内存泄漏，清理缓存或增加内存"
        elif r.check_type == "disk_usage": suggestion = "清理日志和临时文件，考虑扩容存储"
        elif "ping" in r.check_type: suggestion = "检查网络连通性和防火墙规则"
        else: suggestion = "请在 Zabbix 中查看详情并分析原因"

        issues.append({
            "id": r.id, "severity": r.severity,
            "severity_label": severity_label.get(r.severity, r.severity),
            "description": f"{r.host_name} — {r.check_name}：{r.current_value}{r.unit}",
            "host_name": r.host_name, "check_name": r.check_name,
            "current_value": f"{r.current_value}{r.unit}",
            "task_name": r.task.template_name if r.task else "",
            "task_id": r.task_id, "alert_count": item["count"],
            "_max_id": r.id,
            "suggestion": suggestion, "source": "patrol",
        })

    zabbix_issues = []
    seen_zabbix: dict = {}  # 按 (主机, 告警名) 去重并统计频次
    try:
        # 获取最近完成的任务
        recent_tasks = db.query(InspectionTask).filter(
            InspectionTask.finished_at >= time_from,
            InspectionTask.status == "completed",
        ).order_by(InspectionTask.id.desc()).limit(3).all()

        if recent_tasks:
            # 动态解析 Zabbix 凭据：会话态丢失（后端重启/重部署）时回退到系统设置，
            # 不再依赖会失效的 user.zabbix_token，避免 "Bearer None" 静默失败。
            token, api_url = await _resolve_zabbix_token(db, user)
            if not token:
                logger.warning("Zabbix 凭据不可用，跳过 Zabbix 告警拉取")
            else:
                import httpx
                zclient = httpx.AsyncClient(timeout=5, verify=settings.ZABBIX_VERIFY_SSL)
                headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json-rpc"}

                for rt in recent_tasks:
                    # 获取该任务巡检的主机
                    task_hosts = db.query(InspectionResult.host_id, InspectionResult.host_name).filter(
                        InspectionResult.task_id == rt.id
                    ).distinct().all()
                    host_ids = [int(h[0]) for h in task_hosts if h[0]]

                    if not host_ids:
                        continue

                    try:
                        resp = await zclient.post(api_url, json={
                            "jsonrpc":"2.0","method":"event.get",
                            "params":{"hostids":host_ids,"output":["eventid","name","severity","clock"],"selectHosts":["hostid","name","host"],"sortfield":"clock","sortorder":"DESC","limit":50,"source":0,"value":1},
                            "id":rt.id+100}, headers=headers)
                        if resp.status_code != 200:
                            continue
                        data = resp.json()
                        if "result" not in data:
                            continue

                        zsv = {0: "info", 1: "info", 2: "warning", 3: "warning", 4: "critical", 5: "critical"}
                        zsl = {0: "信息", 1: "信息", 2: "警告", 3: "警告", 4: "严重", 5: "严重"}
                        for p in data["result"]:
                            eid = int(p["eventid"])
                            sev = int(p.get("severity", 0))
                            ev_host = ""
                            if p.get("hosts"):
                                ev_host = p["hosts"][0].get("name", p["hosts"][0].get("host", ""))
                            name = p.get("name", "")
                            key = ("zabbix", ev_host, name)
                            if key not in seen_zabbix:
                                seen_zabbix[key] = {"eid": eid, "sev": sev, "ev_host": ev_host,
                                                    "name": name, "task_name": rt.template_name,
                                                    "task_id": rt.id, "count": 1}
                            else:
                                seen_zabbix[key]["count"] += 1
                                if sev > seen_zabbix[key]["sev"]:
                                    seen_zabbix[key]["sev"] = sev
                                    seen_zabbix[key]["eid"] = eid
                    except Exception as e:
                        logger.debug("跳过异常告警条目: %s", e)
                        continue
                await zclient.aclose()
    except Exception as e:
        logger.warning(f"Zabbix 告警查询: {e}")

    for item in seen_zabbix.values():
        sev = item["sev"]
        zabbix_issues.append({
            "id": item["eid"], "severity": zsv.get(sev, "warning"),
            "severity_label": zsl.get(sev, "警告"),
            "description": item["name"],
            "host_name": item["ev_host"] or "—",
            "check_name": "Zabbix告警",
            "current_value": "", "task_name": item["task_name"],
            "task_id": item["task_id"], "alert_count": item["count"],
            "_max_id": item["eid"],
            "suggestion": "在 Zabbix 前端查看详情并处理",
            "source": "zabbix",
        })

    # 3. 合并 patrol + zabbix，过滤仅出现 1 次的问题，按出现频次(alert_count)降序排序，高频问题置顶
    all_issues = [i for i in (issues + zabbix_issues) if i["alert_count"] != 1]
    all_issues.sort(key=lambda i: (-i["alert_count"], SEV_RANK.get(i["severity"], 9), -i.get("_max_id", 0)))
    all_issues = all_issues[:limit]
    for i in all_issues:
        i.pop("_max_id", None)
    # AI 建议缓存：新增 ai_suggestion 字段（有则填文本，无则空串），
    # 原模板 suggestion 字段保持不变（向后兼容），suggestion_source 标记来源。
    if all_issues:
        patrol_ids = [i["id"] for i in all_issues if i.get("source") != "zabbix"]
        if patrol_ids:
            ai_map = {s.result_id: s.suggestion for s in db.query(InspectionSuggestion).filter(
                InspectionSuggestion.result_id.in_(patrol_ids),
                InspectionSuggestion.source == "ai",
            ).all()}
            for i in all_issues:
                if i.get("source") != "zabbix" and i["id"] in ai_map:
                    i["ai_suggestion"] = ai_map[i["id"]]
                    i["suggestion_source"] = "ai"
                else:
                    i["suggestion_source"] = "template" if i.get("source") != "zabbix" else ""
    for i in all_issues:
        if "ai_suggestion" not in i:
            i["ai_suggestion"] = ""
        if "suggestion_source" not in i:
            i["suggestion_source"] = "template" if i.get("source") != "zabbix" else ""
    return all_issues
