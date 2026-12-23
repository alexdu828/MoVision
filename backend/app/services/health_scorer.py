"""健康度评分引擎

五维健康度评分：可用性 30 / 性能 20 / 容量 20 / 硬件健康 20 / 告警状态 10。
- 扣分规则可配置，维度得分 = max(0, 100 - Σ扣分)
- 四项强制降级：一级告警未恢复、硬件异常、数据冗余丧失、对象不可达
- 缺数据维度按 0 分计入并标记未覆盖，不静默重算权重
"""

from typing import Any

from app.models.models import InspectionResult, Severity
from app.services.thresholds import get_health_score_level, score_level_labels


DEFAULT_DIMENSIONS: dict[str, dict[str, Any]] = {
    "availability": {"weight": 30, "label": "可用性"},
    "performance": {"weight": 20, "label": "性能"},
    "capacity": {"weight": 20, "label": "容量"},
    "hardware": {"weight": 20, "label": "硬件健康"},
    "alert": {"weight": 10, "label": "告警状态"},
}

# 旧三维配置迁移：service→可用性、infra→性能、capacity→容量
_LEGACY_DIMENSION_MAP = {
    "service": "availability",
    "infra": "performance",
    "capacity": "capacity",
}

DEFAULT_DEDUCTIONS = {
    "healthy": 0.0,
    "warning": 10.0,
    "error": 25.0,
    "critical": 50.0,
    "unknown": 5.0,
}

# 检查类型 → 评分维度映射（每个检查项只归一个维度）
CHECK_DIMENSION_MAP = {
    # 可用性
    "ping_loss": "availability",
    "ping_response": "availability",
    "port_check": "availability",
    "service_status": "availability",
    "system_uptime": "availability",
    "ssl_expiry": "availability",
    # 性能
    "cpu_usage": "performance",
    "cpu_load": "performance",
    "memory_usage": "performance",
    "disk_io": "performance",
    "network_in": "performance",
    "network_out": "performance",
    "log_error_count": "performance",
    "custom_item": "performance",
    # 容量
    "disk_usage": "capacity",
    "memory_available": "capacity",
    # 硬件健康
    "hardware_health": "hardware",
    "raid_status": "hardware",
    "psu_status": "hardware",
    "fan_status": "hardware",
    "temperature": "hardware",
    "smart_status": "hardware",
    "bmc_health": "hardware",
    # 告警状态
    "alert_status": "alert",
}

HARDWARE_CHECK_TYPES = {
    "hardware_health", "raid_status", "psu_status", "fan_status",
    "temperature", "smart_status", "bmc_health",
}
REDUNDANCY_CHECK_TYPES = {
    "raid_status", "replication_status", "data_redundancy", "storage_redundancy",
}
UNREACHABLE_CHECK_TYPES = {
    "ping_loss", "ping_response", "port_check", "service_status", "system_uptime",
}

# 兼容历史引用（severity → 展示分），新评分不使用该映射
SEVERITY_SCORE = {
    Severity.HEALTHY: 100,
    Severity.WARNING: 60,
    Severity.ERROR: 30,
    Severity.CRITICAL: 0,
    Severity.UNKNOWN: 50,
}

_SEVERITY_NAMES = {
    Severity.HEALTHY: "healthy",
    Severity.WARNING: "warning",
    Severity.ERROR: "error",
    Severity.CRITICAL: "critical",
    Severity.UNKNOWN: "unknown",
}


def _sev_name(sev: Any) -> str:
    if isinstance(sev, Severity):
        return _SEVERITY_NAMES.get(sev, "unknown")
    raw = str(sev or "unknown").lower()
    if raw.startswith("severity."):
        raw = raw.split(".", 1)[1]
    return raw if raw in DEFAULT_DEDUCTIONS else "unknown"


def dimension_for(check_type: str) -> str:
    """检查类型归属维度；未知类型按性能维度计入并保留覆盖信息。"""
    return CHECK_DIMENSION_MAP.get(check_type, "performance")


class HealthScorer:
    """五维健康度评分器"""

    def __init__(self, weight_config: dict | None = None):
        self.dimensions, self.deductions = self._init_config(weight_config)

    def _init_config(self, weight_config: dict | None) -> tuple[dict, dict]:
        dimensions = {k: dict(v) for k, v in DEFAULT_DIMENSIONS.items()}
        deductions = dict(DEFAULT_DEDUCTIONS)

        if not isinstance(weight_config, dict):
            return dimensions, deductions

        # 兼容旧三维模板配置：只映射旧键，缺失的新维度权重置 0
        cfg = weight_config.get("dimensions")
        if isinstance(cfg, dict):
            legacy = set(cfg) <= set(_LEGACY_DIMENSION_MAP) and bool(cfg)
            if legacy:
                for k, v in dimensions.items():
                    v["weight"] = 0
                for old_key, old_cfg in cfg.items():
                    if not isinstance(old_cfg, dict):
                        continue
                    new_key = _LEGACY_DIMENSION_MAP[old_key]
                    dimensions[new_key]["weight"] = old_cfg.get("weight", 0)
                    if old_cfg.get("label"):
                        dimensions[new_key]["label"] = old_cfg["label"]
            else:
                for key, default in dimensions.items():
                    item = cfg.get(key)
                    if isinstance(item, dict):
                        default["weight"] = item.get("weight", default["weight"])
                        if item.get("label"):
                            default["label"] = item["label"]

        raw_deductions = weight_config.get("deductions")
        if isinstance(raw_deductions, dict):
            for key in DEFAULT_DEDUCTIONS:
                val = raw_deductions.get(key)
                if isinstance(val, (int, float)) and not isinstance(val, bool) and val >= 0:
                    deductions[key] = float(val)

        return dimensions, deductions

    def deduction_for(self, severity: Any) -> float:
        return float(self.deductions.get(_sev_name(severity), self.deductions["unknown"]))

    def calculate(self, results: list[InspectionResult]) -> dict[str, Any]:
        """计算五维健康度评分，并应用强制降级。"""
        if not results:
            return self._empty_result()

        dim_items: dict[str, list[InspectionResult]] = {k: [] for k in self.dimensions}
        for r in results:
            dim = dimension_for(getattr(r, "check_type", ""))
            dim_items.setdefault(dim, []).append(r)

        dimension_scores: dict[str, dict[str, Any]] = {}
        total_weighted_score = 0.0
        total_weight = 0.0
        covered_dims = 0

        for dim_key, dim_config in self.dimensions.items():
            items = dim_items.get(dim_key, [])
            weight = float(dim_config.get("weight", 0) or 0)
            if items:
                covered_dims += 1
                deductions = [self.deduction_for(r.severity) for r in items]
                dim_score = max(0.0, round(100.0 - sum(deductions), 1))
            else:
                deductions = []
                dim_score = 0.0

            dimension_scores[dim_key] = {
                "label": dim_config["label"],
                "score": dim_score,
                "weight": weight,
                "covered": bool(items),
                "total_checks": len(items),
                "deduction_total": round(sum(deductions), 1),
                "healthy": sum(1 for r in items if _sev_name(r.severity) == "healthy"),
                "warning": sum(1 for r in items if _sev_name(r.severity) == "warning"),
                "error": sum(1 for r in items if _sev_name(r.severity) == "error"),
                "critical": sum(1 for r in items if _sev_name(r.severity) == "critical"),
                "unknown": sum(1 for r in items if _sev_name(r.severity) == "unknown"),
            }
            total_weighted_score += dim_score * weight
            total_weight += weight

        raw_score = round(total_weighted_score / total_weight, 1) if total_weight > 0 else 0.0

        # 强制降级：任一条命中则等级强制为异常，综合分封顶 59，保留原始分
        forced_reasons = self._forced_downgrade_reasons(results)
        forced = bool(forced_reasons)
        overall_score = min(raw_score, 59.0) if forced else raw_score
        level = score_level_labels()[2] if forced else get_health_score_level(overall_score)

        # 主机得分（按主机独立计算五维）
        host_results: dict[str, list[InspectionResult]] = {}
        for r in results:
            host_results.setdefault(r.host_name, []).append(r)
        host_scores = [self._score_host_group(name, items) for name, items in host_results.items()]

        # 结果级可追溯：维度与扣分
        for r in results:
            r.dimension = dimension_for(getattr(r, "check_type", ""))
            r.deduction = self.deduction_for(r.severity)

        return {
            "overall_score": overall_score,
            "raw_score": raw_score,
            "level": level,
            "forced_downgrade": forced,
            "forced_downgrade_reasons": forced_reasons,
            "dimension_scores": dimension_scores,
            "coverage": {
                "covered_dimensions": covered_dims,
                "total_dimensions": len(self.dimensions),
                "ratio": round(covered_dims / len(self.dimensions), 2) if self.dimensions else 0,
            },
            "deductions": dict(self.deductions),
            "host_scores": sorted(host_scores, key=lambda x: x["score"]),
            "total_hosts": len({r.host_id for r in results}),
            "total_checks": len(results),
            "healthy_count": sum(1 for r in results if _sev_name(r.severity) == "healthy"),
            "warning_count": sum(1 for r in results if _sev_name(r.severity) == "warning"),
            "error_count": sum(1 for r in results if _sev_name(r.severity) == "error"),
            "critical_count": sum(1 for r in results if _sev_name(r.severity) == "critical"),
            "unknown_count": sum(1 for r in results if _sev_name(r.severity) == "unknown"),
        }

    def _forced_downgrade_reasons(self, results: list[InspectionResult]) -> list[str]:
        reasons: list[str] = []
        for r in results:
            ctype = getattr(r, "check_type", "") or ""
            sev = _sev_name(r.severity)
            if ctype == "alert_status" and sev in ("error", "critical"):
                reasons.append("一级告警未恢复")
            if ctype in HARDWARE_CHECK_TYPES and sev in ("error", "critical"):
                reasons.append("硬件异常")
            if ctype in REDUNDANCY_CHECK_TYPES and sev in ("error", "critical"):
                reasons.append("数据冗余丧失")
            if ctype in UNREACHABLE_CHECK_TYPES and sev == "critical":
                reasons.append("对象不可达")
        # 去重并保持顺序
        return list(dict.fromkeys(reasons))

    def _score_host_group(self, name: str, items: list[InspectionResult]) -> dict[str, Any]:
        weighted = 0.0
        total_weight = 0.0
        for dim_key, dim_config in self.dimensions.items():
            dim_items = [r for r in items if dimension_for(r.check_type) == dim_key]
            weight = float(dim_config.get("weight", 0) or 0)
            if dim_items:
                score = max(0.0, 100.0 - sum(self.deduction_for(r.severity) for r in dim_items))
            else:
                score = 0.0
            weighted += score * weight
            total_weight += weight
        score = round(weighted / total_weight, 1) if total_weight else 0.0
        reasons = self._forced_downgrade_reasons(items)
        if reasons:
            score = min(score, 59.0)
        return {
            "host_name": name,
            "score": score,
            "level": score_level_labels()[2] if reasons else get_health_score_level(score),
            "forced_downgrade_reasons": reasons,
            "total": len(items),
            "healthy": sum(1 for r in items if _sev_name(r.severity) == "healthy"),
            "warning": sum(1 for r in items if _sev_name(r.severity) == "warning"),
            "error": sum(1 for r in items if _sev_name(r.severity) == "error"),
            "critical": sum(1 for r in items if _sev_name(r.severity) == "critical"),
        }

    def _empty_result(self) -> dict:
        return {
            "overall_score": 0,
            "raw_score": 0,
            "level": score_level_labels()[2],
            "forced_downgrade": False,
            "forced_downgrade_reasons": [],
            "dimension_scores": {},
            "coverage": {"covered_dimensions": 0, "total_dimensions": len(self.dimensions), "ratio": 0},
            "deductions": dict(self.deductions),
            "host_scores": [],
            "total_hosts": 0,
            "total_checks": 0,
            "healthy_count": 0,
            "warning_count": 0,
            "error_count": 0,
            "critical_count": 0,
            "unknown_count": 0,
        }
