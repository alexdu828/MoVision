"""健康度评分引擎

基于可配置的维度权重和单项评分，计算综合健康度。
"""

from typing import Any

from app.models.models import InspectionResult, Severity


# 检查类型 → 评分维度映射
CHECK_DIMENSION_MAP = {
    "cpu_usage": "infra",
    "cpu_load": "infra",
    "memory_usage": "infra",
    "memory_available": "infra",
    "disk_usage": "infra",
    "disk_io": "infra",
    "network_in": "infra",
    "network_out": "infra",
    "system_uptime": "infra",
    "port_check": "service",
    "service_status": "service",
    "ping_loss": "service",
    "ping_response": "service",
    "ssl_expiry": "security",
    "log_error_count": "security",
    "custom_item": "service",
}

# 严重级别 → 得分映射
SEVERITY_SCORE = {
    Severity.HEALTHY: 100,
    Severity.WARNING: 60,
    Severity.ERROR: 30,
    Severity.CRITICAL: 0,
    Severity.UNKNOWN: 50,
}


class HealthScorer:
    """健康度评分器"""

    def __init__(self, weight_config: dict | None = None):
        self.dimensions = self._init_dimensions(weight_config)

    def _init_dimensions(self, weight_config: dict | None) -> dict:
        """初始化评分维度"""
        defaults = {
            "infra": {"weight": 40, "label": "基础设施"},
            "service": {"weight": 30, "label": "服务可用性"},
            "security": {"weight": 20, "label": "安全合规"},
            "capacity": {"weight": 10, "label": "容量风险"},
        }

        if not weight_config or "dimensions" not in weight_config:
            return defaults

        config = weight_config["dimensions"]
        for key, default in defaults.items():
            if key in config:
                default["weight"] = config[key].get("weight", default["weight"])
                default["label"] = config[key].get("label", default["label"])

        return defaults

    def calculate(self, results: list[InspectionResult]) -> dict[str, Any]:
        """计算健康度评分"""
        if not results:
            return self._empty_result()

        # 按维度分组
        dim_items: dict[str, list[InspectionResult]] = {}
        for r in results:
            dim = CHECK_DIMENSION_MAP.get(r.check_type, "service")
            if dim not in dim_items:
                dim_items[dim] = []
            dim_items[dim].append(r)

        # 计算各维度得分
        dimension_scores = {}
        total_weighted_score = 0
        total_weight = 0

        for dim_key, dim_config in self.dimensions.items():
            items = dim_items.get(dim_key, [])
            if not items:
                continue

            dim_score = self._score_dimension(items)
            dimension_scores[dim_key] = {
                "label": dim_config["label"],
                "score": dim_score,
                "weight": dim_config["weight"],
                "total_checks": len(items),
                "healthy": sum(1 for r in items if r.severity == Severity.HEALTHY),
                "warning": sum(1 for r in items if r.severity == Severity.WARNING),
                "error": sum(1 for r in items if r.severity == Severity.ERROR),
                "critical": sum(1 for r in items if r.severity == Severity.CRITICAL),
            }
            total_weighted_score += dim_score * dim_config["weight"]
            total_weight += dim_config["weight"]

        overall_score = round(total_weighted_score / total_weight, 1) if total_weight > 0 else 0

        # 统计
        hosts = set(r.host_id for r in results)
        host_results = {}
        for r in results:
            if r.host_name not in host_results:
                host_results[r.host_name] = []
            host_results[r.host_name].append(r)

        host_scores = [
            {
                "host_name": name,
                "score": self._score_host(items),
                "total": len(items),
                "healthy": sum(1 for r in items if r.severity == Severity.HEALTHY),
                "warning": sum(1 for r in items if r.severity == Severity.WARNING),
                "error": sum(1 for r in items if r.severity == Severity.ERROR),
                "critical": sum(1 for r in items if r.severity == Severity.CRITICAL),
            }
            for name, items in host_results.items()
        ]

        return {
            "overall_score": overall_score,
            "dimension_scores": dimension_scores,
            "host_scores": sorted(host_scores, key=lambda x: x["score"]),
            "total_hosts": len(hosts),
            "total_checks": len(results),
            "healthy_count": sum(1 for r in results if r.severity == Severity.HEALTHY),
            "warning_count": sum(1 for r in results if r.severity == Severity.WARNING),
            "error_count": sum(1 for r in results if r.severity == Severity.ERROR),
            "critical_count": sum(1 for r in results if r.severity == Severity.CRITICAL),
        }

    def _score_dimension(self, items: list[InspectionResult]) -> float:
        """计算维度得分（单项平均）"""
        if not items:
            return 0
        total = sum(SEVERITY_SCORE.get(r.severity, 50) for r in items)
        return round(total / len(items), 1)

    def _score_host(self, items: list[InspectionResult]) -> float:
        """计算主机得分"""
        if not items:
            return 0
        total = sum(SEVERITY_SCORE.get(r.severity, 50) for r in items)
        return round(total / len(items), 1)

    def _empty_result(self) -> dict:
        return {
            "overall_score": 0,
            "dimension_scores": {},
            "host_scores": [],
            "total_hosts": 0,
            "total_checks": 0,
            "healthy_count": 0,
            "warning_count": 0,
            "error_count": 0,
            "critical_count": 0,
        }
