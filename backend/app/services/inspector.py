"""巡检执行引擎核心

职责：
1. 接收模板 → 展开为检查任务
2. 并发采集 Zabbix 数据
3. 执行阈值判断
4. 汇总结果并评分
"""

import asyncio
import logging
import math
import re
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from app.config import settings
from app.models.models import (
    InspectionTemplate, InspectionTask, InspectionResult, TrendRisk,
    TaskStatus, Severity,
)
from app.zabbix.client import (
    ZabbixClient, HostService, ItemService, HistoryService, TrendService,
)
from app.services.health_scorer import HealthScorer
from app.services.item_matcher import (
    MULTI_INSTANCE_SPECS, classify_item_key, resolve_matches, normalize_value,
)

logger = logging.getLogger(__name__)

# Zabbix 监控项 key 与检查类型的映射
CHECK_ITEM_MAP = {
    "cpu_usage": "system.cpu.util[,user]",
    "cpu_load": "system.cpu.load[all,avg1]",
    "memory_usage": "vm.memory.size[pused]",
    "memory_available": "vm.memory.size[available]",
    "disk_usage": "vfs.fs.size[/,pused]",
    "disk_io": "vfs.dev.read[/sda,ops]",
    "network_in": "net.if.in[eth0,bytes]",
    "network_out": "net.if.out[eth0,bytes]",
    "system_uptime": "system.uptime",
    "ping_loss": "icmppingloss",
    "ping_response": "icmppingsec",
    "hardware_health": "",
    "raid_status": "",
    "psu_status": "",
    "fan_status": "",
    "temperature": "",
    "smart_status": "",
    "bmc_health": "",
}

# 默认 key 回退候选：不同主机网卡名/挂载点不一致（eth0/ens192、/ 与 /data 等），
# 单靠硬编码 key 会导致大量 N/A。给出常见变体，解析时按顺序尝试，命中即止。
CHECK_ITEM_FALLBACK = {
    "network_in": [
        "net.if.in[eth0,bytes]", "net.if.in[eth1,bytes]",
        "net.if.in[ens160,bytes]", "net.if.in[ens192,bytes]",
        "net.if.in[em1,bytes]", "net.if.in[bond0,bytes]",
    ],
    "network_out": [
        "net.if.out[eth0,bytes]", "net.if.out[eth1,bytes]",
        "net.if.out[ens160,bytes]", "net.if.out[ens192,bytes]",
        "net.if.out[em1,bytes]", "net.if.out[bond0,bytes]",
    ],
    "disk_usage": [
        "vfs.fs.size[/,pused]", "vfs.fs.size[/data,pused]",
        "vfs.fs.size[/home,pused]", "vfs.fs.size[/var,pused]",
        "vfs.fs.size[/opt,pused]",
    ],
}


# Zabbix delay 单位表（评审 C1）：新鲜度判定窗口 = max(2×采集间隔, 宽限下限)
_DELAY_UNIT_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400}
# 灵活间隔（如 "1/30s"、"0/1-5,1h"）取尾段单位近似；"0"（默认采集间隔）不匹配→回落宽限
_DELAY_TAIL_RE = re.compile(r"(\d+)\s*([smhd])\s*$")
# 无固定轮询间隔的监控项类型（Zabbix item.type）：trapper=2、calculated=15、SNMP trap=17、dependent=18。
# 这类项由推送/依赖/计算触发（如每日 00:05 更新的昨日使用时长），delay 常为 "0"，
# 不能套用 10 分钟宽限，否则每个业务日都会误判数据陈旧。
_NON_SCHEDULED_ITEM_TYPES = {"2", "15", "17", "18"}


class InspectionEngine:
    """巡检执行引擎"""

    def __init__(self, zabbix_token: str, api_url: str | None = None,
                 timeout: int | None = None, verify: bool | None = None):
        self.zabbix_token = zabbix_token
        # 连接参数由调用方从系统设置解析传入（缺省回退 env）：
        # 引擎裸建 ZabbixClient() 会忽略 DB 配置，导致 UI 改地址/SSL 不生效
        self.api_url = api_url
        self.timeout = timeout
        self.verify = verify

    async def run(self, template: InspectionTemplate, db: Session,
                  trigger_type: str = "manual",
                  task: InspectionTask | None = None) -> InspectionTask:
        """执行一次巡检。trigger_type=test 表示巡检预览，不参与周期报告聚合。

        M9：支持传入已落库的任务行（异步触发先返回 task_id 再后台执行）。
        """
        if task is None:
            # 创建任务记录
            task = InspectionTask(
                template_id=template.id,
                template_name=template.name,
                status=TaskStatus.RUNNING,
                trigger_type=trigger_type,
                started_at=datetime.now(),
            )
            db.add(task)
            db.commit()
            db.refresh(task)

        try:
            # 执行检查
            results = await self._execute_checks(template, task)

            # 批量保存结果
            for r in results:
                db.add(r)
            db.commit()

            # 持久化七类趋势风险（含 source/algorithm/native_function/fallback_reason）
            for r in results:
                tr = getattr(r, "_trend_analysis", None)
                if not tr:
                    continue
                db.add(TrendRisk(
                    task_id=task.id, template_id=template.id,
                    template_name=template.name,
                    host_id=r.host_id, host_name=r.host_name, host_ip=r.host_ip,
                    check_type=r.check_type, check_name=r.check_name,
                    item_id=r.item_id, item_key=r.item_key, instance=r.instance,
                    trend_type=tr.get("trend_type", ""),
                    trend_label=tr.get("trend_label", ""),
                    risk_level=tr.get("risk_level", "ok"),
                    current_value=tr.get("current"),
                    threshold=tr.get("threshold"),
                    forecast_value=tr.get("forecast_value"),
                    timeleft_days=tr.get("timeleft_days"),
                    source=tr.get("source", "local"),
                    algorithm=tr.get("algorithm", ""),
                    native_function=tr.get("native_function"),
                    fallback_reason=tr.get("fallback_reason"),
                    confidence=tr.get("confidence"),
                    backtest_mape=tr.get("backtest_mape"),
                    data_points=int(tr.get("data_points") or 0),
                    quality=tr.get("quality"),
                    details=tr.get("details"),
                ))
            db.commit()

            # v1.9.1 无数据语义：模板未匹配到主机或全部检查无结果时，
            # 不按 0 分收尾（0 分会被周/月报与计划报告均分当作"全线严重"），
            # 而是以 overall_score=None 完成，_avg/UI 均按 None 显示 '—' 并跳过。
            if not results:
                logger.warning(
                    f"模板 {template.id} 无任何检查结果（未匹配主机或全部 N/A），"
                    "标记为无数据任务（overall_score=None，不参与均分）"
                )
                task.status = TaskStatus.COMPLETED
                task.overall_score = None
                task.total_hosts = 0
                task.total_checks = 0
                task.healthy_count = 0
                task.warning_count = 0
                task.error_count = 0
                task.critical_count = 0
                task.finished_at = datetime.now()
                task.duration_seconds = (task.finished_at - task.started_at).total_seconds()
                db.commit()
            else:
                # 计算评分和统计
                scorer = HealthScorer(template.weight_config)
                score_result = scorer.calculate(results)

                # 更新任务汇总
                task.status = TaskStatus.COMPLETED
                task.finished_at = datetime.now()
                task.duration_seconds = (task.finished_at - task.started_at).total_seconds()
                task.total_hosts = score_result["total_hosts"]
                task.total_checks = score_result["total_checks"]
                task.healthy_count = score_result["healthy_count"]
                task.warning_count = score_result["warning_count"]
                task.error_count = score_result["error_count"]
                task.critical_count = score_result["critical_count"]
                task.overall_score = score_result["overall_score"]
                task.score_detail = {
                    "overall_score": score_result["overall_score"],
                    "raw_score": score_result.get("raw_score"),
                    "level": score_result.get("level"),
                    "forced_downgrade": score_result.get("forced_downgrade", False),
                    "forced_downgrade_reasons": score_result.get("forced_downgrade_reasons", []),
                    "dimension_scores": score_result.get("dimension_scores", {}),
                    "coverage": score_result.get("coverage", {}),
                    "deductions": score_result.get("deductions", {}),
                }
                db.commit()

            # 故障单生命周期同步：巡检结果即恢复信号（预览任务不参与；失败不影响巡检结果落库）
            if trigger_type != "test":
                try:
                    from app.services.patrol_fault_service import apply_hook
                    apply_hook(db, results)
                except Exception:
                    logger.exception("巡检故障单同步异常（已忽略）")

        except Exception as e:
            logger.exception("巡检执行失败")
            task.status = TaskStatus.FAILED
            task.error_message = (str(e).strip() or type(e).__name__)[:2000]
            task.finished_at = datetime.now()
            db.commit()

        db.refresh(task)
        return task

    async def _execute_checks(
        self, template: InspectionTemplate, task: InspectionTask
    ) -> list[InspectionResult]:
        """执行模板中的所有巡检指标"""
        checks = template.checks or []
        host_group_ids = template.host_group_ids or []

        async with ZabbixClient(url=self.api_url, timeout=self.timeout, verify=self.verify) as client:
            client._auth_token = self.zabbix_token
            host_svc = HostService(client)
            item_svc = ItemService(client)
            history_svc = HistoryService(client)

            # 获取目标主机：hostids+groupids 单次 host.get（AND 语义即「选中且在组内」，
            # 替代旧两次调用 + 本地交集，省一次全组拉取）
            host_ids = getattr(template, 'host_ids', None) or []
            hosts = await host_svc.get_hosts(host_ids=host_ids or None, group_ids=host_group_ids)
            if not hosts:
                logger.warning(f"模板 {template.id} 未匹配到任何主机")
                return []

            # 评审 C1：Zabbix host.status=0 表示启用/监控中，status=1 表示未监控；
            # 未监控主机 lastvalue 可能冻结在历史值或为 0，纳入评估会产生假"健康"。
            # 过滤并记名日志（任务日志可审计）。
            skipped = [h for h in hosts if str(h.get("status", "0")) != "0"]
            if skipped:
                names = ", ".join(str(h.get("name") or h.get("host", "?")) for h in skipped[:5])
                logger.info(
                    f"模板 {template.id} 跳过 {len(skipped)}/{len(hosts)} 台未监控主机"
                    f"（status≠0，数据不参评）: {names}"
                )
                hosts = [h for h in hosts if str(h.get("status", "0")) == "0"]
            if not hosts:
                logger.warning(f"模板 {template.id} 匹配的主机均已禁用，无巡检结果")
                return []

            # 为每台主机展开巡检指标
            all_results = []
            semaphore = asyncio.Semaphore(settings.INSPECTION_CONCURRENCY)

            async def check_host(host: dict):
                """单主机巡检包装：信号量限流下执行该主机的全部检查项。"""
                async with semaphore:
                    return await self._check_single_host(
                        host, checks, client, item_svc, history_svc, task
                    )

            tasks = [check_host(host) for host in hosts]
            # v1.9.1 主机级隔离：单台主机异常不拖垮整轮；全部主机失败时才整体失败
            host_results = await asyncio.gather(*tasks, return_exceptions=True)
            host_failures: list[Exception] = []
            for host, res in zip(hosts, host_results):
                if isinstance(res, Exception):
                    host_failures.append(res)
                    logger.warning(
                        f"主机 {host.get('name', host.get('host', '?'))} 巡检失败（已隔离）: {res}"
                    )
                    continue
                all_results.extend(res)
            if not all_results and host_failures:
                # 无一成功：整轮按失败处理，保留首因供任务 error_message 展示
                raise RuntimeError(f"全部 {len(hosts)} 台主机巡检失败: {host_failures[0]}")

        return all_results

    async def _check_single_host(
        self,
        host: dict,
        checks: list[dict],
        client: ZabbixClient,
        item_svc: ItemService,
        history_svc: HistoryService,
        task: InspectionTask,
    ) -> list[InspectionResult]:
        """对单台主机执行所有检查"""
        host_id = int(host["hostid"])
        host_name = host.get("name", host.get("host", ""))
        host_ip = ""
        interfaces = host.get("interfaces", [])
        if interfaces:
            host_ip = interfaces[0].get("ip", "")

        results = []
        host_checks = [
            c for c in checks
            if c.get("enabled", True) and c.get("type") != "alert_status"
        ]
        if not host_checks:
            return results

        # 判断是否需要全量监控项（模糊 / 通配符 / 多实例自动发现）
        def _needs_full(c: dict) -> bool:
            cls = classify_item_key(self._effective_item_key(c))
            if cls in ("keyword", "wildcard"):
                return True
            return cls == "empty" and c.get("type", "") in MULTI_INSTANCE_SPECS

        if any(_needs_full(c) for c in host_checks):
            # 一次取回该主机全部监控项，本地完成各检查项匹配（一台主机一次 API 调用）
            items = await item_svc.get_by_host(host_id)
        else:
            # 快路径：仅精确 key / 默认候选，批量 filter 查询
            all_keys = []
            for c in host_checks:
                eff = self._effective_item_key(c)
                keys = [eff] if eff else self._default_item_keys(c)
                for k in keys:
                    if k and k not in all_keys:
                        all_keys.append(k)
            items = await item_svc.get_by_keys(host_id, all_keys) if all_keys else []

        # 趋势/容量数据预取：本主机趋势分析项 + 容量预测项一次 trend.get（替代逐项串行 RTT）
        from app.services.capacity_forecast import CAPACITY_TYPES
        from app.services.trend_service import CHECK_TREND_TYPE
        trend_map: dict[int, list[dict]] = {}
        trend_item_ids: list[int] = []
        for check in host_checks:
            ctype = check.get("type", "")
            # 七类趋势指标与容量预测项统一预取 30 天趋势（每主机一次批量 trend.get）
            if (not check.get("trend_analysis", False)
                    and ctype not in CAPACITY_TYPES
                    and ctype not in CHECK_TREND_TYPE):
                continue
            eff_key = self._effective_item_key(check)
            default_keys = self._default_item_keys(check) if not eff_key else []
            _, ms = resolve_matches(ctype, eff_key, items, default_keys)
            selected = check.get("matched_items")
            for m in ms:
                if selected is not None and (m.get("instance") or "") not in set(selected):
                    continue
                iid = int(m["item"]["itemid"])
                if iid not in trend_item_ids:
                    trend_item_ids.append(iid)
        if trend_item_ids:
            try:
                trend_map = await self._fetch_trends(client, trend_item_ids)
            except Exception as e:
                logger.warning(f"趋势数据批量预取失败 host={host_id}: {e}")

        for check in host_checks:
            ctype = check.get("type", "")
            eff_key = self._effective_item_key(check)
            default_keys = self._default_item_keys(check) if not eff_key else []
            _, matches = resolve_matches(ctype, eff_key, items, default_keys)

            # matched_items=null 表示不筛选；显式空数组表示用户取消勾选全部实例
            selected_instances = check.get("matched_items")
            raw_match_count = len(matches)
            if selected_instances is not None:
                selected_set = set(selected_instances)
                matches = [m for m in matches if (m.get("instance") or "") in selected_set]

            if not matches:
                # 精确 key 未命中 / 模糊、通配、发现无匹配 / 默认候选均不存在
                reason = "未选择匹配实例" if raw_match_count and selected_instances == [] else "监控项不存在"
                results.append(InspectionResult(
                    task_id=task.id,
                    host_id=host_id,
                    host_name=host_name,
                    host_ip=host_ip,
                    check_type=ctype,
                    check_name=check.get("name", ""),
                    item_key="",
                    severity=Severity.UNKNOWN,
                    current_value=f"N/A ({reason})",
                ))
                continue

            base_name = (check.get("name") or "").strip()
            for m in matches:
                item = m["item"]
                inst = m.get("instance") or ""
                item_key = item["key_"]
                try:
                    # 评审 C1：新鲜度/支持状态闸门——主机失联或监控项停更时 lastvalue 冻结旧值，
                    # 直接判阈值会产出系统性假"健康"（评审实证：3 天未上报仍 HEALTHY）。
                    # 陈旧/不受支持 → UNKNOWN，原因入 current_value、机读元数据入 detail.freshness
                    issue = self._freshness_issue(item)
                    if issue is not None:
                        display_name = base_name or item.get("name", item_key)
                        if inst:
                            display_name = f"{display_name} · {inst}"
                        results.append(InspectionResult(
                            task_id=task.id,
                            host_id=host_id,
                            host_name=host_name,
                            host_ip=host_ip,
                            check_type=ctype,
                            check_name=display_name,
                            item_key=item_key,
                            item_id=int(item["itemid"]),
                            instance=inst or None,
                            current_value=f"N/A ({issue['reason']})",
                            severity=Severity.UNKNOWN,
                            detail={"freshness": issue},
                        ))
                        continue
                    # 获取最新值（pfree 等按需归一为使用率，保证阈值方向一致）
                    last_value = item.get("lastvalue", "")
                    raw_value = normalize_value(
                        ctype, m.get("mode", ""), self._parse_float(last_value)
                    )
                    unit = check.get("unit") or item.get("units", "")
                    display_value = self._format_value(check, last_value, raw_value, unit)

                    # 阈值判断（全部实例统一阈值）
                    severity = self._evaluate_threshold(raw_value, check)
                    warning_desc = self._describe_threshold(check.get("warning", {}))
                    error_desc = self._describe_threshold(check.get("error", {}))

                    # 多实例扇出时 check_name 附带实例标签，便于报告/告警区分
                    display_name = base_name or item.get("name", item_key)
                    if inst:
                        display_name = f"{display_name} · {inst}"

                    result = InspectionResult(
                        task_id=task.id,
                        host_id=host_id,
                        host_name=host_name,
                        host_ip=host_ip,
                        check_type=ctype,
                        check_name=display_name,
                        item_key=item_key,
                        item_id=int(item["itemid"]),
                        instance=inst or None,
                        current_value=display_value,
                        raw_value=raw_value,
                        unit=unit,
                        severity=Severity(severity),
                        warning_threshold=warning_desc,
                        error_threshold=error_desc,
                    )

                    # 趋势分析（可选）
                    if check.get("trend_analysis", False) and raw_value is not None:
                        try:
                            trend_result = self._analyze_trend(
                                trend_map.get(int(item["itemid"]), []), raw_value
                            )
                            result.trend_value = trend_result.get("trend_value")
                            result.trend_deviation = trend_result.get("deviation")
                            result.has_anomaly = trend_result.get("is_anomaly", False)
                            if result.has_anomaly:
                                result.anomaly_detail = trend_result.get("detail")
                        except Exception as e:
                            logger.warning(f"趋势分析失败 host={host_id} item={item_key}: {e}")

                    # 容量预测（磁盘/内存使用率）：按近期日均增速外推耗尽倒计时，
                    # 不满足置信门槛（下降/波动大/样本少/超 90 天）则不输出
                    if ctype in CAPACITY_TYPES and raw_value is not None:
                        try:
                            from app.services.capacity_forecast import forecast_capacity
                            fc = forecast_capacity(
                                trend_map.get(int(item["itemid"]), []), raw_value
                            )
                            if fc is not None:
                                result.detail = {"capacity_forecast": fc.to_dict()}
                        except Exception as e:
                            logger.warning(f"容量预测失败 host={host_id} item={item_key}: {e}")

                    # 七类趋势分析（Zabbix 8.0 原生优先 / 本地兜底）：
                    # 仅对已预取 30 天趋势数据的指标执行；结果暂挂对象，落库后写 TrendRisk
                    if raw_value is not None and int(item["itemid"]) in trend_map:
                        try:
                            from app.services.capacity_forecast import _daily_means
                            from app.services.trend_service import analyze_series, risk_level
                            series = [v for _d, v in _daily_means(trend_map[int(item["itemid"])])]
                            # 阈值取结构化配置（warning 优先，其次 error），保留 operator 方向；
                            # 未配置阈值时仅预测不判定风险。
                            cfg = None
                            for key in ("warning", "error"):
                                c = check.get(key) or {}
                                if c.get("value") is not None:
                                    cfg = c
                                    break
                            th_val = None
                            th_op = "gt"
                            if cfg is not None:
                                try:
                                    th_val = float(cfg.get("value"))
                                    th_op = str(cfg.get("operator") or "gt")
                                except (TypeError, ValueError):
                                    th_val = None
                            from app.services.ai.mcp import (
                                call_registered_mcp_tool, get_mcp_clients,
                            )

                            async def _mcp_caller(tool_name, arguments):
                                def _audit(**entry):
                                    from app.database import SessionLocal
                                    from app.services.ai.mcp_audit import record_mcp_call
                                    adb = SessionLocal()
                                    try:
                                        record_mcp_call(adb, **entry)
                                    finally:
                                        adb.close()
                                return await call_registered_mcp_tool(
                                    tool_name, arguments, audit=_audit, scene="forecast",
                                )

                            mcp_caller = _mcp_caller if get_mcp_clients() else None
                            tr = await analyze_series(
                                ctype, series, current=raw_value, threshold=th_val,
                                operator=th_op,
                                zabbix_client=client, item_id=int(item["itemid"]),
                                mcp_caller=mcp_caller,
                                cache_key=f"{self.api_url or ''}:{int(item['itemid'])}",
                            )
                            tr["risk_level"] = risk_level(tr)
                            if tr.get("risk"):
                                result._trend_analysis = tr
                        except Exception as e:
                            logger.warning(
                                f"七类趋势分析失败 host={host_id} item={item_key}: {e}")

                    results.append(result)
                except Exception as e:
                    # v1.9.1 检查项级隔离：单个值/格式/API 异常只丢该项并落 UNKNOWN，
                    # 不拖垮该主机与整轮巡检
                    logger.warning(f"检查项处理失败 host={host_id} item={item_key}: {e}")
                    display_name = base_name or item.get("name", item_key)
                    if inst:
                        display_name = f"{display_name} · {inst}"
                    results.append(InspectionResult(
                        task_id=task.id,
                        host_id=host_id,
                        host_name=host_name,
                        host_ip=host_ip,
                        check_type=ctype,
                        check_name=display_name,
                        item_key=item_key,
                        instance=inst or None,
                        current_value="N/A (检查异常)",
                        severity=Severity.UNKNOWN,
                    ))

        # 告警状态伪检查项：由 Zabbix 活动问题合成，覆盖「告警状态」维度。
        # 取数失败不影响本轮巡检，仅不产出该项（维度按未覆盖处理）。
        try:
            from app.zabbix.client import EventService
            problems = await EventService(client).get_problems(host_ids=[host_id], limit=50) or []
            results.append(self._build_alert_status_result(task.id, host_id, host_name, host_ip, problems))
        except Exception as e:
            logger.warning(f"告警状态取数失败 host={host_id}: {e}")

        return results

    @staticmethod
    def _build_alert_status_result(
        task_id: int, host_id: int, host_name: str, host_ip: str, problems: list[dict]
    ) -> InspectionResult:
        """将 Zabbix 活动问题映射为 alert_status 结果。

        严重级别：disaster/high → critical；average → error；warning → warning；
        information/未分类 → healthy（信息级不扣分）。
        """
        max_sev = 0
        active = []
        for p in problems:
            try:
                sev = int(p.get("severity", 0) or 0)
            except (TypeError, ValueError):
                sev = 0
            if sev < 2:  # information 级别不计入活动告警
                continue
            max_sev = max(max_sev, sev)
            active.append({
                "eventid": str(p.get("eventid", "")),
                "name": str(p.get("name", "")),
                "severity": sev,
                "acknowledged": bool(p.get("acknowledged", False)),
                "clock": p.get("clock"),
            })
        if max_sev >= 4:
            severity = Severity.CRITICAL
        elif max_sev == 3:
            severity = Severity.ERROR
        elif max_sev == 2:
            severity = Severity.WARNING
        else:
            severity = Severity.HEALTHY
        return InspectionResult(
            task_id=task_id,
            host_id=host_id,
            host_name=host_name,
            host_ip=host_ip,
            check_type="alert_status",
            check_name="告警状态",
            item_key="",
            current_value=f"{len(active)} 个活动告警" if active else "无活动告警",
            raw_value=float(len(active)),
            severity=severity,
            detail={"active_problems": active[:20], "max_severity": max_sev},
        )

    def _effective_item_key(self, check: dict) -> str:
        '''解析检查项的有效 item_key 输入。

        显式 item_key 原样返回（可能是精确 key / 关键字 / 通配符）；
        兼容旧版 params.mount_point / params.device 写法（折算为精确 key）。
        '''
        item_key = (check.get("item_key") or "").strip()
        if item_key:
            return item_key
        ctype = check.get("type", "")
        params = check.get("params", {}) or {}
        if ctype == "disk_usage" and params.get("mount_point"):
            return f"vfs.fs.size[{params['mount_point']},pused]"
        if ctype == "disk_io" and params.get("device"):
            return f"vfs.dev.read[{params['device']},ops]"
        return ""

    def _default_item_keys(self, check: dict) -> list[str]:
        '''留空且非多实例类型时的默认候选 key（主 key + 常见变体回退）。

        多实例类型（磁盘/网卡）留空走自动发现，不再使用本候选列表。
        '''
        ctype = check.get("type", "")
        base = CHECK_ITEM_MAP.get(ctype, "")
        if not base:
            return []
        keys = [base]
        if ctype in CHECK_ITEM_FALLBACK:
            keys.extend(CHECK_ITEM_FALLBACK[ctype])
        return keys

    def _format_value(self, check: dict, raw_str: str, raw_val: float | None, unit: str) -> str:
        """格式化显示值（运行时间转换 / 值映射）"""
        # 值映射优先（自定义监控项）：精确匹配，杜绝 "1" 子串误配 "10"/"15"；
        # 数值 0 也参与匹配（不再被空串判断吞掉）
        vmap = check.get("value_map")
        if vmap and raw_str is not None:
            rs = str(raw_str).strip()
            candidates = {rs}
            if raw_val is not None and math.isfinite(raw_val):
                if float(raw_val).is_integer():
                    candidates.add(str(int(raw_val)))
                candidates.add(str(raw_val))
            for m in vmap:
                if "value" not in m:
                    continue
                mv = str(m.get("value")).strip()
                if mv in candidates:
                    return m.get("label", raw_str)
        # 运行时间转换
        if check.get("type") == "system_uptime" and raw_val is not None:
            secs = int(raw_val)
            # 检测是否为 Unix 时间戳（开机时刻）: 大于 2000-01-01 的时间戳
            if secs > 946684800:
                from datetime import datetime as dt
                boot_time = dt.fromtimestamp(secs)
                now = dt.now()
                delta = now - boot_time
                d = delta.days
                h = delta.seconds // 3600
                m = (delta.seconds % 3600) // 60
                parts = []
                if d: parts.append(f"{d}天")
                if h: parts.append(f"{h}小时")
                if m: parts.append(f"{m}分")
                return "".join(parts) if parts else f"{delta.seconds}秒"
            # 纯秒数转换
            days = secs // 86400
            hours = (secs % 86400) // 3600
            mins = (secs % 3600) // 60
            parts = []
            if days: parts.append(f"{days}天")
            if hours: parts.append(f"{hours}小时")
            if mins: parts.append(f"{mins}分")
            return "".join(parts) if parts else f"{secs}秒"
        # 数值型指标（CPU/内存利用率等）：整数保持整数，浮点数只保留 2 位小数，避免长尾小数；
        # NaN/Inf（Zabbix 偶发文本）不参与 int()/格式化，以原文展示避免整轮崩溃
        if raw_val is not None:
            if isinstance(raw_val, float) and not math.isfinite(raw_val):
                return raw_str or "N/A (非数值)"
            if float(raw_val).is_integer():
                return str(int(raw_val))
            return f"{raw_val:.2f}"
        return raw_str or ""

    def _evaluate_threshold(self, value: float | None, check: dict) -> str:
        """阈值判断（非有限值/非法阈值/未知运算符一律 UNKNOWN，不得静默判健康）"""
        if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
            return Severity.UNKNOWN
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            return Severity.UNKNOWN
        if not math.isfinite(numeric):
            return Severity.UNKNOWN

        error_cfg = check.get("error", {})
        warning_cfg = check.get("warning", {})
        for cfg in (error_cfg, warning_cfg):
            if not self._cfg_active(cfg):
                continue
            op = cfg.get("operator", "gt")
            if op not in ("gt", "lt", "gte", "lte", "eq", "ne"):
                return Severity.UNKNOWN
            try:
                threshold = float(cfg.get("value"))
            except (TypeError, ValueError):
                return Severity.UNKNOWN
            if not math.isfinite(threshold):
                return Severity.UNKNOWN

        if self._cfg_active(error_cfg) and self._compare(numeric, error_cfg.get("operator", "gt"), float(error_cfg.get("value"))):
            return Severity.CRITICAL
        if self._cfg_active(warning_cfg) and self._compare(numeric, warning_cfg.get("operator", "gt"), float(warning_cfg.get("value"))):
            return Severity.WARNING

        return Severity.HEALTHY

    @staticmethod
    def _cfg_active(cfg: dict) -> bool:
        """阈值配置生效判定：配置存在且显式给出 value（允许 0 作为合法阈值）。

        旧实现用 cfg.get('value') 的真值判断，阈值为 0 时（如丢包 gt 0）被静默当作未配置。
        """
        return bool(cfg) and cfg.get("value") is not None

    def _compare(self, value: float, operator: str, threshold: float) -> bool:
        """比较运算"""
        if operator == "gt":
            return value > threshold
        elif operator == "lt":
            return value < threshold
        elif operator == "gte":
            return value >= threshold
        elif operator == "lte":
            return value <= threshold
        elif operator == "eq":
            return value == threshold
        elif operator == "ne":
            return value != threshold
        raise ValueError(f"不支持的阈值运算符: {operator}")

    def _describe_threshold(self, cfg: dict) -> str:
        """生成阈值描述文本"""
        if not cfg:
            return ""
        op_map = {"gt": ">", "lt": "<", "gte": "≥", "lte": "≤", "eq": "=", "ne": "≠"}
        raw_op = cfg.get("operator", "gt")
        op = op_map.get(raw_op, raw_op)
        val = cfg.get("value")
        return f"{op} {val}" if op and val is not None and val != "" else ""

    def _parse_float(self, value: Any) -> float | None:
        """尝试将值转为浮点数"""
        if value is None or value == "":
            return None
        try:
            parsed = float(value)
        except (ValueError, TypeError):
            return None
        return parsed if math.isfinite(parsed) else None

    def _parse_delay_seconds(self, delay: Any) -> float | None:
        """解析 Zabbix 监控项 delay（评审 C1）。

        简单形式 "30s"/"5m"/"1h"/"1d" 直接解析；无单位纯数字（如 "86400"）按秒解析；
        灵活间隔（如 "1/30s"、"0/1-5,1h"）取尾段单位近似；"0"（默认采集间隔）
        或无法识别返回 None，新鲜度判定回落宽限窗口下限。
        """
        if delay is None:
            return None
        raw = str(delay).strip()
        if raw.isdigit():
            seconds = float(raw)
            return seconds if seconds > 0 else None
        m = _DELAY_TAIL_RE.search(raw)
        if not m:
            return None
        return float(m.group(1)) * _DELAY_UNIT_SECONDS[m.group(2)]

    def _freshness_issue(self, item: dict) -> dict | None:
        """数据新鲜度/支持状态判定（评审 C1）：正常返回 None，否则返回问题信息 dict。

        - state=1（不受支持）：lastvalue 为历史错误串，不再反映现状，不参与阈值判定；
        - 末次上报超过 max(2×采集间隔, ITEM_STALE_GRACE_SECONDS)：数据陈旧。主机失联后
          Zabbix 保留旧 lastvalue，无此判定会拿冻结值误判健康；
        - lastclock 为 0/缺失（从未采集）：不重复判定，走既有空值 UNKNOWN 路径。
        """
        if str(item.get("state", "0")) == "1":
            return {"kind": "unsupported", "reason": "监控项不受支持（Zabbix state=1）"}
        lastclock = self._parse_float(item.get("lastclock"))
        if not lastclock or lastclock <= 0:
            return None
        age = datetime.now().timestamp() - lastclock
        grace = float(settings.ITEM_STALE_GRACE_SECONDS)
        delay_sec = self._parse_delay_seconds(item.get("delay"))
        if delay_sec is None and str(item.get("type", "0")) in _NON_SCHEDULED_ITEM_TYPES:
            # 推送/依赖/计算类监控项没有固定采集间隔，无法按 wall-clock 判定停更；
            # 保留 Zabbix state 判定，数据新鲜度由依赖链/主机级检查覆盖。
            return None
        stale_after = max(2 * delay_sec, grace) if delay_sec else grace
        if age <= stale_after:
            return None
        last_str = datetime.fromtimestamp(int(lastclock)).strftime("%Y-%m-%d %H:%M:%S")
        return {
            "kind": "stale",
            "lastclock": int(lastclock),
            "age_seconds": round(age),
            "stale_after_seconds": round(stale_after),
            "reason": (
                f"数据陈旧：末次上报 {last_str}，距今 {self._humanize_delta(age)}，"
                f"超出窗口 {self._humanize_delta(stale_after)}"
            ),
        }

    @staticmethod
    def _humanize_delta(seconds: float) -> str:
        """时长人性化（秒→中文可读，用于陈旧原因文案）。"""
        if seconds < 60:
            return f"{int(seconds)}秒"
        if seconds < 3600:
            return f"{seconds / 60:.0f}分钟"
        if seconds < 86400:
            return f"{seconds / 3600:.1f}小时"
        return f"{seconds / 86400:.1f}天"

    async def _fetch_trends(self, client: ZabbixClient, item_ids: list[int]) -> dict[int, list[dict]]:
        """一次 trend.get 批量取回本主机全部趋势项（替代逐项串行 RTT），按 itemid 分组。"""
        if not item_ids:
            return {}
        from datetime import timedelta
        trend_svc = TrendService(client)
        rows = await trend_svc.get(
            item_ids=item_ids,
            time_from=datetime.now() - timedelta(days=max(settings.TREND_DAYS, settings.BASELINE_DAYS)),
        )
        grouped: dict[int, list[dict]] = {}
        for t in rows or []:
            grouped.setdefault(int(t.get("itemid", 0)), []).append(t)
        return grouped

    def _analyze_trend(self, trend_data: list[dict], current_value: float) -> dict:
        """趋势分析：计算当前值相对基线的偏离程度（纯计算，数据由 _fetch_trends 批量提供）"""

        if not trend_data:
            return {"is_anomaly": False}

        # 提取平均值
        values = [float(t.get("value_avg", 0)) for t in trend_data if t.get("value_avg")]

        if len(values) < 10:  # 数据点太少，不做分析
            return {"is_anomaly": False}

        import statistics
        mean = statistics.mean(values)
        stdev = statistics.stdev(values) if len(values) > 1 else 0

        if stdev == 0:
            deviation = 0
        else:
            deviation = (current_value - mean) / stdev

        # Z-score > 2 或 < -2 视为异常
        is_anomaly = abs(deviation) > 2

        return {
            "trend_value": round(mean, 2),
            "deviation": round(deviation, 2),
            "is_anomaly": is_anomaly,
            "detail": {
                "baseline_mean": round(mean, 2),
                "baseline_std": round(stdev, 2),
                "current": current_value,
                "z_score": round(deviation, 2),
                "data_points": len(values),
            } if is_anomaly else None,
        }
