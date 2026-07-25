"""F5/F7/F8/F9/F11/F12 人工走查清单（机器可索引，默认 skip）。

这些用例因涉及「等待 TTL 过期 / 断网模拟 / 跨路由会话缓存」等时序与
状态交互，难以在 CI 中确定性自动化，故保留为人工走查。本模块把清单登记进
pytest 收集结果，便于回归报告统一呈现与追踪；运行时不阻塞流水线。

运行方式（在 backend/ 下）：
    python -m pytest -m manual --collect-only   # 列出全部人工走查项
    python -m pytest -m manual                   # 以 skip 形式呈现（默认）
    # 若希望强制失败以「提醒未执行」，去掉下方 @pytest.mark.skip 即可

人读版 runbook 见：docs/AI走查清单_F5-F12.md
"""

import pytest

pytestmark = [pytest.mark.manual, pytest.mark.skip(reason="人工走查用例：需按清单手动验证，详见 docs/AI走查清单_F5-F12.md")]


class TestManualWalkthroughF5F12:
    """Zabbix 当前问题 · AI 功能 — 人工走查清单（F5/F7/F8/F9/F11/F12）。"""

    def test_F5_drawer_row_analyze_button(self):
        """
        F5｜抽屉内逐条按钮
        步骤：
          1. 打开「查看汇总」抽屉，定位一条「未分析」的真实告警。
          2. 该行右上角应出现「AI 分析」按钮。
          3. 点击该按钮 → 触发按需分析，结果写入会话缓存并渲染到该行。
        预期：未分析项不再只有文字提示，出现分析结果。
        通过判据：点击后该行展示 AI 建议，且再次展开无需重新分析（命中缓存）。
        """

    def test_F7_cache_expiry_and_refresh(self):
        """
        F7｜缓存过期与刷新
        步骤：
          1. 对一条真实告警完成 AI 分析。
          2. 等待超过缓存 TTL（见前端 CACHE_TTL 配置）后刷新问题列表。
          3. 该真实告警应显示 `⏰ 已过期·点击刷新` 标记。
          4. 点击刷新 → 仅该过期真实告警被重新计算。
        预期：仅过期真实告警重算，未过期项与噪音项不变。
        通过判据：刷新后该告警重新调用 AI 并刷新结果，其它项无新增调用。
        """

    def test_F8_refresh_expired_batch(self):
        """
        F8｜刷新过期（批量）
        步骤：
          1. 多条真实告警分析后，等待部分超过 TTL。
          2. 打开抽屉，点击 footer 的「刷新过期」。
        预期：仅 isStale（已过期）的真实告警被重算。
        通过判据：未过期项不触发 AI 调用，过期项结果被更新。
        """

    def test_F9_cross_route_cache_retained(self):
        """
        F9｜跨路由保留
        步骤：
          1. 在 /reports 完成若干真实告警的 AI 分析。
          2. 切到其它路由（如 /dashboard），再返回 /reports。
        预期：已分析结果仍在（会话缓存未丢失）。
        通过判据：返回后不重复调用 AI，原分析结果原样展示。
        """

    def test_F11_network_failure_recoverable(self):
        """
        F11｜异常·网络失败
        步骤：
          1. 断开后端 / 让请求超时（如 DevTools 阻断 /api/v1/**）。
          2. 对一条真实告警点击「AI 分析」。
        预期：进入缓存错误态，显示可恢复的提示文案，界面不崩溃。
        通过判据：恢复网络后点击刷新可重新分析并正常渲染。
        """

    def test_F12_empty_list_disables_analyze(self):
        """
        F12｜空列表
        步骤：
          1. 使「当前问题」返回空列表（无告警）。
          2. 观察工具栏「全部分析（真实告警）」按钮状态。
        预期：「全部分析」按钮禁用（disabled）。
        通过判据：空列表下不触发任何 AI 请求，按钮不可点击。
        """
