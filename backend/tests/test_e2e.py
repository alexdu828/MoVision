"""把前端 Playwright E2E 套件接入后端 pytest，形成统一回归。

运行方式（在 backend/ 下）：
    python -m pytest                 # 后端单测 + 前端 E2E 一并执行
    python -m pytest -m e2e          # 仅跑前端 E2E
    python -m pytest -m "not e2e"    # 仅跑后端单测

实现：本用例通过子进程调用 frontend/ 的 `npx playwright test`，
把 E2E 结果纳入 pytest 报告。前端 E2E 经 page.route 桩化全部
/api/v1/**，脱机可跑，不依赖真实 Zabbix / AI 额度。

环境缺失（无 node / npx / @playwright/test / 浏览器）时自动 skip，
保证后端 pytest 在无前端工具链的机器上仍可正常通过。
"""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
FRONTEND_DIR = REPO_ROOT / "frontend"


def _require_tool(name: str) -> str:
    """返回工具绝对路径，缺失则抛 FileNotFoundError。"""
    path = shutil.which(name)
    if not path:
        raise FileNotFoundError(name)
    return path


@pytest.mark.e2e
def test_frontend_e2e():
    """子进程驱动 frontend/e2e 的 Playwright 套件，断言全部通过。"""
    if not FRONTEND_DIR.exists():
        pytest.skip(f"未找到前端目录：{FRONTEND_DIR}")

    # 探测工具链；任一缺失即优雅 skip（不阻塞后端回归）
    try:
        npx = _require_tool("npx")
    except FileNotFoundError:
        pytest.skip("未安装 node/npx，跳过前端 E2E（需在装有 Node 的机器上运行）")

    node_modules = FRONTEND_DIR / "node_modules" / "@playwright"
    if not node_modules.exists():
        pytest.skip("未安装 @playwright/test，跳过前端 E2E（请先在 frontend/ 执行 npm install）")

    cmd = [npx, "playwright", "test", "--reporter=line"]
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(FRONTEND_DIR),
            capture_output=True,
            text=True,
            timeout=600,
        )
    except subprocess.TimeoutExpired:
        pytest.fail("前端 E2E 执行超时（>600s）")

    if proc.returncode != 0:
        # 完整输出透传给 pytest 报告，便于定位失败用例
        sys.stdout.write(proc.stdout)
        sys.stderr.write(proc.stderr)
        pytest.fail(
            f"前端 E2E 未全部通过（returncode={proc.returncode}）。\n"
            f"可单独进入 frontend/ 执行 `npx playwright test` 复现。"
        )
