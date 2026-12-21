"""通用响应 Schema"""

from pydantic import BaseModel


class HealthScoreSummary(BaseModel):
    """健康度评分概览"""
    overall_score: float
    level: str  # 健康/亚健康/告警/严重
    dimension_scores: dict = {}
    host_scores: list[dict] = []
    trend: list[dict] = []  # 历史评分趋势


class PaginatedResponse(BaseModel):
    """分页响应"""
    items: list
    total: int
    page: int
    page_size: int
    total_pages: int
