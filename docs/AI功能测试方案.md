# Zabbix 当前问题 · AI 功能测试方案

> 覆盖范围：前端 `frontend/src/views/Reports.vue` 的「Zabbix 当前问题」AI 分析功能（批量分析 / 自动分析 / 逐条按需分析 / 噪音识别 / 缓存过期），以及后端 `ai_analyzer.py` 的 Markdown→HTML 渲染与 XSS 防护。
> 适用环境：测试机 `http://10.10.60.108:8081`（已部署最新镜像）；本地可用 `npm run dev` + Playwright 跑 E2E。

## 1. 背景与改动回顾

本次针对「Zabbix 当前问题」AI 功能做了三处统一：

| 触发方式 | 行为 |
|---|---|
| `全部分析（真实告警）`（工具栏 / 抽屉 footer） | 仅对**非噪音**告警调 AI；噪音被跳过并提示 |
| 自动分析（`autoTrigger` 开关） | 仅对**非噪音**告警 fire-and-forget 触发；噪音不自动分析 |
| 逐条「AI 分析」按钮（主表行 / 抽屉行） | **始终可用**（含噪音），按需求分析，不点不耗额度 |

噪音判定：`isNoise(name)` 做子串匹配，规则来自后端 `GET /settings/noise-rules`，默认兜底 `['虚拟机未运行', 'VMware Tools 未运行']`。

## 2. 测试分层策略

| 层级 | 工具 | 覆盖 | 是否就绪 |
|---|---|---|---|
| 后端单元 | pytest | Markdown 渲染回归 + XSS 防护（14 例） | ✅ `backend/tests/test_ai_markdown.py` |
| 后端单元 | pytest | AI Provider 调用链（3 例） | ✅ `backend/tests/test_ai_provider.py` |
| 前端 E2E | Playwright | 用户可操作路径（F1/F2/F3/F4/F6/F10） | ✅ `frontend/e2e/ai-analysis.spec.ts` |
| 前端 E2E | Playwright | 巡检报告·勾选多份→批量导出 zip（R1） | ✅ `frontend/e2e/ai-analysis.spec.ts` |
| 前端手动走查 | 人工 | 剩余用例（F5/F7/F8/F9/F11/F12） | ✅ `backend/tests/test_e2e_manual.py` + `docs/AI走查清单_F5-F12.md` |

## 3. 前端 E2E 用例（Playwright，脱机可跑）

E2E 通过 `page.route('**/api/v1/**')` 拦截并桩化全部后端接口，AI 端点返回固定建议，**不依赖真实 Zabbix / AI 模型额度**，可在任意装有 Chromium 的机器运行。

### 3.1 桩数据

```text
真实告警：1001 CPU 使用率过高(严重) / 1002 磁盘空间不足(一般严重)
噪音告警：2001 虚拟机未运行 on esxi-01(警告)
噪音规则：["虚拟机未运行","VMware Tools 未运行"]
```

### 3.2 用例

> 交互说明：列表每行的「AI 分析」引用按钮在**首次展开 popover 时会自动触发 `runAi`**（`toggleAi` 行为），所以用例只需点一次引用按钮即可触发分析；弹层内的按钮为「重新分析」用。

| 用例 | 场景 | 关键断言 |
|---|---|---|
| F1 | 噪音默认折叠 | `.zbx-noise-fold` 可见；主表无「虚拟机未运行」行；点 `折叠噪音` 开关切「全显」后该行出现 |
| F2 | 批量只分析真实告警 | 点「全部分析（真实告警）」→ 成功 toast 含「已跳过 1 条噪音」；`ai-analyze` 请求 eventid ∈ {1001,1002}，**不含 2001** |
| F3 | 抽屉分母/跳过提示 | 打开「查看汇总」→ 头部显示「已分析 2 / 2 条真实告警（已忽略噪音 1 条）」 |
| F4 | 逐条按需·含噪音 | 切「全显」→ 噪音行点「AI 分析」引用按钮（首次展开自动触发）→ 该行 `ai-analyze` 请求 eventid = 2001（证明噪音可手动按需分析） |
| F6 | 自动分析排除噪音 | 开「自动分析」→ 点问题「刷新」→ `ai-analyze` 请求 eventid ∈ {1001,1002}，**不含 2001** |
| F10 | 异常·模型未配置 | 桩 AI 端点返回 500（无字符串 `detail`）→ 弹层显示中文兜底「AI 分析失败，请检查系统设置中的 AI 模型配置」 |
| R1 | 巡检报告勾选→批量导出 zip | 桩报告列表 → 勾选 2 份巡检报告 → 点「批量导出」→ 断言 `POST /reports/export-batch` 的 `items` 仅含被勾选 2 份、下载文件名 `patrol_reports_*.zip`、落盘文件为合法 zip 且含 `.html`/`.pdf` |

### 3.3 运行方式

```bash
cd frontend
npm install                 # 安装 @playwright/test（已加入 devDependencies）
npm run test:e2e            # 自动用本地 Chrome 起 dev server(5173) 并跑 e2e/
```

> - `playwright.config.ts` 已配置 `webServer` 自动拉起 `npm run dev`（端口 5173），`reuseExistingServer` 在本地复用已起服务。
> - 已设 `use.channel: 'chrome'`，直接驱动本地 Mac 的 Google Chrome，**无需下载 Chromium**（如需 CI 无头环境，可改为默认 channel 或预装 Chromium）。

### 3.4 统一一键回归（pytest + playwright）

前端 E2E 已通过 `backend/tests/test_e2e.py` **接入后端 pytest**：该用例以子进程调用
`frontend/e2e` 的 Playwright 套件，使 `python -m pytest` 一处命令同时覆盖后端单测与前端 E2E；
无 Node / Playwright 环境时自动 `skip`，不阻塞后端回归。

```bash
# 方式一：统一一键回归（推荐）
./scripts/regression.sh                 # 后端单测 + 前端 E2E（无前端环境自动 skip）

# 方式二：直接进 backend 跑 pytest（等价效果）
cd backend
python3 -m pytest                      # 后端单测 + 前端 E2E + 人工走查(skip)
python3 -m pytest -m e2e               # 仅前端 E2E
python3 -m pytest -m "not e2e"         # 仅后端单测
python3 -m pytest -m manual --collect-only   # 列出 F5-F12 人工走查项
```

## 4. 手动功能走查用例（人工）

> 人工走查项已登记为机器可索引的 skip 用例：`backend/tests/test_e2e_manual.py`，
> 勾选式 runbook 见 `docs/AI走查清单_F5-F12.md`。

| 编号 | 场景 | 操作步骤 | 预期 | 通过判据 |
|---|---|---|---|---|
| F5 | 抽屉内逐条按钮 | 汇总抽屉中某未分析真实告警 | 行右上角有「AI 分析」按钮，点击写入缓存并渲染 | 未分析项不再只有文字提示 |
| F7 | 缓存过期与刷新 | 等超 TTL 后刷新 | 真实告警显示 `⏰ 已过期·点击刷新`；点刷新重算 | 仅过期真实告警重算 |
| F8 | 刷新过期（批量） | 抽屉 footer「刷新过期」 | 仅 `isStale` 的真实告警被重算 | 未过期项不动 |
| F9 | 跨路由保留 | 切到其它页再回 /reports | 已分析结果仍在（会话缓存） | 不重复调用 AI |
| F11 | 异常·网络失败 | 断后端/超时后点分析 | 缓存错误态，显示提示文案 | 界面可恢复 |
| F12 | 空列表 | 当前问题为空 | 「全部分析」按钮禁用 | 不触发空请求 |

## 5. 后端渲染专项（已纳入 CI 建议）

- R1：`**加粗**`→`<strong>`、`*斜体*`、`` `代码` ``、`#`~`####`、`ul/ol class="ai-list"`、`> 引用`、代码块转义、空输入正确转换。
- R2：XSS——`<script>`、`<img onerror>` 被转义；允许标签 `onclick` 丢弃、`class` 保留。
- R3：LLM 输出 `<strong>` 不被二次转义（回归用例已断言）。

运行：
```bash
cd backend
python3 -m pytest tests/test_ai_markdown.py tests/test_ai_provider.py -q   # 17 passed
```

## 6. 通过标准

- 统一回归 `./scripts/regression.sh` 跑通：后端单测全绿 + 前端 E2E（F1/F2/F3/F4/F6/F10、巡检报告批量导出 R1）全绿（无前端环境时该项 skip）；
- 后端单测（17 例）全绿；
- 手动走查（F5/F7/F8/F9/F11/F12）按 `docs/AI走查清单_F5-F12.md` 全绿（pytest 中以 `skip` 形式登记于 `test_e2e_manual.py`）；
- 前端 `npm run build` 通过、lint 0 报错。

## 7. 已知边界（非缺陷）

- 自研简单 Markdown 渲染器对 `a*b*c` 会误判为斜体；LLM 概览场景不产出此类文本，无需处理。
- 本地因缺 `psycopg2` 编译环境无法跑后端全量套件，建议测试机/CI 跑完整 `pytest`。
