#!/usr/bin/env bash
# Zabbix Patrol —— 统一一键回归命令
#
# 在 backend/ 下用 pytest 统一驱动：
#   - 后端单元测试（tests/test_*.py，纯单元/桩，本地可跑）
#   - 前端 E2E（tests/test_e2e.py 子进程调用 frontend/e2e 的 Playwright）
#   - 人工走查清单（tests/test_e2e_manual.py，标记 manual，默认 skip）
#
# 用法：
#   ./scripts/regression.sh              # 后端单测 + 前端 E2E（无前端环境自动 skip）
#   ./scripts/regression.sh --manual     # 额外把 F5-F12 人工走查项以 skip 形式列出
#   ./scripts/regression.sh -m e2e       # 仅前端 E2E
#   ./scripts/regression.sh -m "not e2e" # 仅后端单测
#   其余参数原样透传给 pytest
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND="$ROOT/backend"

# 收集透传参数
EXTRA=()
if [ "${1:-}" = "--manual" ]; then
  # 默认已包含 manual（skip），此开关仅作语义提示
  shift
fi
EXTRA=("$@")

echo "================================================================"
echo " Zabbix Patrol 统一回归 (pytest + playwright)"
echo " 后端目录: $BACKEND"
echo "================================================================"

cd "$BACKEND"

# 存在 venv 则直接用其解释器（activate 无可执行位，-x 判断会漏；避免空串参数传给 pytest）
PY=python3
if [ -x "$BACKEND/.venv/bin/python" ]; then
  PY="$BACKEND/.venv/bin/python"
fi

"$PY" -m pytest ${EXTRA[@]+"${EXTRA[@]}"}

# 汇总提示
echo
echo "----------------------------------------------------------------"
echo " 回归完成。说明："
echo "  - 前端 E2E 无 Node/Playwright 环境时会自动 skip（不阻塞）。"
echo "  - F5/F7/F8/F9/F11/F12 为人工走查项（默认 skip），"
echo "    人读清单见 docs/AI走查清单_F5-F12.md。"
echo "----------------------------------------------------------------"
