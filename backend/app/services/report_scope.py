"""报告与聚合查询的统一任务过滤口径。

- 设备聚合（全局综合报告、模板组计划报告、分类分析、健康度、近期问题、容量预测）：
  仅 ``scope="device"``、completed、排除巡检预览。
- 业务链报告：仅 ``scope="business"`` + 指定链、completed、排除巡检预览。
"""

from app.models.models import InspectionTask, TaskStatus


def device_task_conditions() -> tuple:
    """设备维度聚合/报告的公共过滤条件（不含时间窗与模板范围）。"""
    return (
        InspectionTask.scope == "device",
        InspectionTask.status == TaskStatus.COMPLETED,
        InspectionTask.trigger_type != "test",
    )


def business_scope_conditions() -> tuple:
    """业务链维度任务的基础条件（不含链与时间窗）。"""
    return (
        InspectionTask.scope == "business",
        InspectionTask.status == TaskStatus.COMPLETED,
        InspectionTask.trigger_type != "test",
    )


def business_task_conditions(chain_id: int) -> tuple:
    """业务链维度报告的公共过滤条件（不含时间窗）。"""
    return (*business_scope_conditions(), InspectionTask.chain_id == chain_id)
