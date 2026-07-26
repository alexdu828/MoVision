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
    # 复用报告的 compute_report_alerts 口径（对齐"巡检报告-告警列表"区），
    # 跨近 7 天所有 completed 任务聚合，保证面板与报告口径一致。
    from app.services.report_service import compute_report_alerts
    SEV = {"info": 0, "warning": 2, "error": 3, "critical": 4}
    tasks = db.query(InspectionTask).filter(
        InspectionTask.finished_at >= time_from,
        InspectionTask.status == "completed",
    ).all()

    severity_label = {"warning": "警告", "error": "错误", "critical": "严重"}
    agg: dict = {}
    for t in tasks:
        res = db.query(InspectionResult).filter(
            InspectionResult.task_id == t.id,
            InspectionResult.severity.in_(["warning", "error", "critical"]),
        ).all()
        entries, _ = compute_report_alerts(res, t.finished_at or datetime.now())
        for e in entries:
            key = (e.host_name, e.check_name)
            cur = agg.get(key)
            if cur is None:
                agg[key] = {
                    "host": e.host_name, "check": e.check_name,
                    "severity": e.severity, "count": 1,
                    "result_id": e.result_id, "val": f"{e.current_value}{e.unit}",
                    "task_name": t.template_name or "", "task_id": t.id,
                    "triggered_at": e.triggered_at, "is_resolved": e.is_resolved,
                    "duration_hours": e.duration_hours,
                }
            else:
                cur["count"] += 1
                if SEV.get(e.severity, 0) > SEV.get(cur["severity"], 0):
                    cur["severity"] = e.severity
                    cur["result_id"] = e.result_id
                    cur["val"] = f"{e.current_value}{e.unit}"

    def _suggestion_for(check_name: str) -> str:
        cn = check_name or ""
        if "cpu" in cn.lower(): return "检查进程负载，考虑扩容或优化代码"
        if "内存" in cn or "memory" in cn.lower(): return "排查内存泄漏，清理缓存或增加内存"
        if "磁盘" in cn or "disk" in cn.lower(): return "清理日志和临时文件，考虑扩容存储"
        if "ping" in cn.lower(): return "检查网络连通性和防火墙规则"
        return "请在 Zabbix 中查看详情并分析原因"

    issues = []
    for cur in agg.values():
        issues.append({
            "id": cur["result_id"], "severity": cur["severity"],
            "severity_label": severity_label.get(cur["severity"], cur["severity"]),
            "description": f"{cur['host']} — {cur['check']}：{cur['val']}",
            "host_name": cur["host"], "check_name": cur["check"],
            "current_value": cur["val"],
            "task_name": cur["task_name"], "task_id": cur["task_id"],
            "alert_count": cur["count"], "_max_id": cur["result_id"],
            "suggestion": _suggestion_for(cur["check"]), "source": "patrol",
            "triggered_at": cur["triggered_at"].strftime("%Y-%m-%d %H:%M") if cur["triggered_at"] else "",
            "is_resolved": cur["is_resolved"], "duration_hours": cur["duration_hours"],
        })

    # 3. 合并巡逻问题（已移除 zabbix 实时源，避免与前端"Zabbix 当前问题"面板重复），
    #    按 D3 决策：单次 warning 不展示，error/critical 无条件展示。
    all_issues = [
        i for i in issues
        if not (i["severity"] == "warning" and i["alert_count"] == 1)
    ]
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
