# Zabbix 智能巡检系统 (Patrol)

> 当前版本：**v1.9.2** — 变更记录见 [docs/CHANGELOG.md](docs/CHANGELOG.md)。

基于 Zabbix API 的自动化智能巡检工具，提供 WEB 管理界面和定时任务支持。

## 架构

```
├── backend/          # FastAPI 后端
│   ├── app/
│   │   ├── main.py           # 应用入口
│   │   ├── config.py         # 配置管理
│   │   ├── database.py       # 数据库连接
│   │   ├── models/           # SQLAlchemy 数据模型
│   │   ├── schemas/          # Pydantic Schema
│   │   ├── routers/          # API 路由
│   │   ├── services/         # 业务逻辑
│   │   └── zabbix/           # Zabbix API 客户端
│   ├── migrations/           # Alembic 数据库迁移（链头 0017）
│   └── entrypoint.sh         # 容器入口：等库 → alembic upgrade head → uvicorn
├── frontend/         # Vue3 + Element Plus 前端
├── docker/           # backend.Dockerfile / frontend.Dockerfile / nginx.conf
├── docs/             # CHANGELOG / 生产部署手册 / 用户操作手册
├── tests/            # 部署后黑盒/灰盒冒烟（需外部服务，见 tests/README.md）
└── docker-compose.yml        # Docker Compose（集成 Zabbix 栈）
```

## 快速开始

### 前提

- Zabbix 7.4 已部署（与本项目的一键部署方案集成）
- Docker + Docker Compose

### 部署

```bash
# 前置：同主机已部署 Zabbix 7.4 栈（提供 zabbix74-net 网络、zabbix74-postgres、zabbix74-web）
# 1. 一键部署（自动构建镜像 + 自动 alembic 建表 + 启动）
bash deploy.sh

# 2. 访问前端
# http://<服务器IP>:8081
# 使用初始管理员账号登录（默认 admin；若 .env 未设 PATROL_ADMIN_PASSWORD，deploy.sh 会自动生成随机密码并打印）。未改密前登录页会自动展示初始账密，首次登录强制改密，改密后提示消失；详见 docs/CHANGELOG.md v1.4.0；首次使用请在「系统设置」配置 Zabbix API 凭据
```

> `deploy.sh` 会：检测/创建依赖网络 → 生成随机 `PATROL_JWT_SECRET` → 若未设初始管理员密码则生成随机强密码并打印 → 尝试继承同机 Zabbix 栈的 `POSTGRES_PASSWORD` → 部署前预检（preflight）→ 清理跨项目孤儿容器 → 本地构建（或按 `PATROL_REGISTRY` 拉取/离线加载）镜像后 `docker compose up -d` → 等待后端 `healthy`。后端 `entrypoint.sh` 在启动时已自动执行 `alembic upgrade head`，无需手动建表。

> 生产环境（无外网 / 人工部署）请参见 **[docs/生产部署手册.md](docs/生产部署手册.md)**：离线镜像包（`bash deploy.sh bundle` → `docker load` → `bash deploy.sh --offline`）、部署前预检、升级回滚与故障排查。

### 使用镜像仓库（多机分发 / 离线复用，避免重复构建）

首次 `deploy.sh` 会在本机构建后端（需安装 gcc/cairo 等编译依赖，耗时较长）与前端镜像。把镜像推到仓库后，后续新机器 / 重装可直接拉取，跳过本地构建：

```bash
# 1. 在已构建好镜像的机器上，打标签并推送（已验证：阿里云 ACR 北京实例）
REGISTRY=registry.cn-beijing.aliyuncs.com/baimoinfo_docker_repo/
docker login --username=<用户名> registry.cn-beijing.aliyuncs.com
docker tag patrol-backend:latest  ${REGISTRY}patrol-backend:latest
docker tag patrol-frontend:latest ${REGISTRY}patrol-frontend:latest
docker push ${REGISTRY}patrol-backend:latest
docker push ${REGISTRY}patrol-frontend:latest

# 2. 在新机器上，.env 配置仓库前缀（必须以 "/" 结尾）
echo 'PATROL_REGISTRY=registry.cn-beijing.aliyuncs.com/baimoinfo_docker_repo/' >> .env

# 3. 部署（deploy.sh 检测到 PATROL_REGISTRY 后默认改为「拉取」模式）
bash deploy.sh            # 从仓库拉取镜像，不再本地构建
# 如需强制本地构建：bash deploy.sh --build
```

> 已推送版本：`baimoinfo_docker_repo/patrol-backend:latest`、`baimoinfo_docker_repo/patrol-frontend:latest`（北京 ACR）。`deploy.sh` 支持 `--build` / `--no-build`（强制拉取）/ `--no-cache` / `--offline` / `bundle` 参数覆盖默认行为。

### 数据库迁移

后端 `entrypoint.sh` 在启动时已自动执行 `alembic upgrade head`，无需手动建表。

> 已知迁移基线缺陷已修复：原 `0001` 迁移漏建 `patrol_periodic_reports` / `patrol_periodic_report_tasks` / `patrol_settings` / `patrol_login_logs` / `patrol_inspection_suggestions` 五张表，且 `patrol_schedule_jobs` 缺 `notify_method` 等列，导致 `alembic upgrade head` 在 `0004`/`0005` 报错。现已在 `0001` 补齐（详见 `backend/migrations/versions/0001_create_patrol_tables.py`）。**全新数据库**直接 `bash deploy.sh` 即可；若旧库已部分建表，请先 `DROP` 所有 `patrol_*` 表与 `alembic_version` 再重建。
>
> 方向B 本地账号体系：新增迁移 `0007_local_auth`，为 `patrol_users` 增补 `password_hash` / `password_version` / `must_change_password` / `is_active` 字段并新建 `patrol_audit_logs` 审计日志表。后端 `entrypoint.sh` 启动时的 `alembic upgrade head` 会自动应用。**注意**：若 `patrol_users` 已存在旧账号（如旧模型的 `Admin`），种子不会触发，需在库内为该账号设置 `password_hash` 并置 `is_active=1`、`must_change_password=1` 后才能登录（首登强制改密）。
>
> **v1.3.0 综合报告重构（含不兼容变更）**：迁移 `0010_add_digest_reports` 新建 `patrol_digest_reports` 综合报告表，并**删除废弃的 `patrol_periodic_reports` 配置表**（旧配置数据随表移除，升级前务必先备份 `patrol_*` 表）。迁移 `0011_add_digest_biz_date` 为综合报告新增 `biz_date` 业务日期列并加 `UNIQUE(period_type, biz_date)` 唯一约束；升级时会自动回填历史数据并去重（同一业务日期仅保留 id 最大的一条），无需手工清理。迁移 `0012_add_category_json` 为综合报告新增 `category_json` 分类分析数据列（纯增量，无数据风险）。
>
> **v1.5.0 汇总分析计划改造（含破坏性变更，无存量兼容）**：迁移 `0013_add_report_plans` 新建 `patrol_report_plans` 并为报告表加 `plan_id` 双轨列（纯新增）。迁移 `0014_drop_periodic_reports` **DROP `patrol_periodic_report_tasks` 表、`patrol_schedule_jobs` 的通知/报告 5 列、`patrol_inspection_tasks.ai_overview` 列**——旧定时任务上的收件配置不自动搬迁，升级后请在「巡检计划」页重新建立计划；升级到建好首个计划之前周期报告完全静默（巡检照常执行），请在工作日窗口内完成配置。**升级前必须备份 `patrol_*` 表。**
>
> **v1.9.1/v1.9.2 评审修复批次**：迁移 `0016_review_hardening` 将 `patrol_inspection_tasks.template_id` 放开 NOT NULL 并改外键 ON DELETE SET NULL（删模板保留全部历史任务）、新增 (status, finished_at) 复合索引、清理下线设置键；迁移 `0017_digest_biz_date_not_null` 将综合报告判重键 `biz_date` 收紧为 NOT NULL（兜底回填存量 NULL 行）。两者随 entrypoint 自动应用，升级前照常备份。
>
> **v1.9.2 升级注意**：① SMTP 投递现校验服务器证书，自签证书内网网关请在「系统设置 → 通知配置 → TLS 模式」选「关闭」；② 旧「跳过 SSL 验证」开关语义反转为「启用 SSL 校验」，存量部署升级后请核对该开关；③ 后端容器改非 root（uid 1001）运行。
>
> **v1.10.1 安全收紧升级注意**：① Zabbix SSL 校验默认开启——自签证书的 Zabbix 升级后二选一：将 CA 证书 bundle 只读挂载进后端容器并设 `PATROL_ZABBIX_CA_BUNDLE`（推荐，挂载方式见 docker-compose.yml 注释），或显式设 `PATROL_ZABBIX_VERIFY_SSL=false`（风险：失去中间人防护，仅限内网自签场景）；DB 已存「false」的存量部署不强制迁移，升级后请核对「系统设置 → 连接配置」开关。② Zabbix 连接建议使用专用只读账号或 API Token，而非 Zabbix 内置 Admin 账号（最小权限原则）。③ 登录页「初始账密提示」公开端点默认关闭，需要时显式设 `PATROL_EXPOSE_DEFAULT_CREDENTIALS=true`（公开暴露管理员明文密码，风险自负）。

### 本地开发

```bash
# 后端（Python 3.12+；weasyprint 需系统库 pango/cairo，macOS: brew install pango cairo gdk-pixbuf libffi）
cd backend
cp .env.example .env
# .env 必须手工填强随机 PATROL_JWT_SECRET（openssl rand -hex 32）——config fail-fast，缺失/弱值拒绝启动
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000

# 前端
cd frontend
npm ci
npm run dev

# 测试（后端单测 + 迁移 smoke，无需外部服务；e2e 需 node/playwright）
cd backend && python -m pytest -m "not e2e and not manual"
# 或一键回归：bash scripts/regression.sh
```

### 测试与检查入口

| 范围 | 命令 | 说明 |
|------|------|------|
| 后端单测/集成 | `cd backend && python -m pytest -m "not e2e and not manual"` | 使用 SQLite/桩，不依赖外部服务 |
| 后端轻量静态检查 | `ruff check backend/app backend/tests` | 只启用语法/未定义名称类规则（见 `ruff.toml`） |
| 前端类型检查 | `cd frontend && npm run typecheck` | `vue-tsc --noEmit` |
| 前端 E2E | `cd frontend && npm run test:e2e` | 脱机 mock API，使用本地 Chrome |
| 部署后冒烟 | `BASE_URL=... ADMIN_PASSWORD=... pytest tests/test_blackbox_smoke.py -v` | 黑盒/灰盒层说明见 `tests/README.md` |

环境变量示例：Compose/部署使用根 `.env.example`，本地直启后端使用 `backend/.env.example`。

## 功能模块

| 模块 | 功能 |
|------|------|
| **巡检概览** | 健康度 KPI、趋势图（点击数据点下钻任务详情）、最近报告；临时巡检入口在「巡检模板」行内「巡检」按钮（v1.8.1 起） |
| **巡检模板** | 定义检查项、目标主机组、阈值、评分权重 |
| **巡检记录** | 查看历史巡检结果、导出 HTML/PDF/JSON 报告、勾选批量导出 zip / 批量删除 |
| **巡检计划** | 汇总分析计划：一组模板 × 周期(日/周/月) × 发送时刻 × 收件人；保存后自动编排巡检执行（v1.5.0） |
| **执行任务** | 巡检计划页行内抽屉查看：计划自动编排任务的启停/手动执行/历史（v1.5.1 起不再是独立页） |
| **巡检报告** | 三段式：巡检记录 · 计划报告（团队轨）· 全局综合报告（管理层轨）+ Zabbix 当前问题；报告行内「记录」可钻取原始巡检记录（v1.6.1） |
| **用户管理** | 本地账号增删、角色（admin/operator/viewer）、禁用/重置密码（仅 admin） |
| **系统设置** | Zabbix 连接凭据、系统名称/Logo、通知渠道（企业微信/钉钉/邮件）、AI 分析、全局报告调度、登录日志 |

### 报告机制（v1.5.0 双轨）

**计划报告（团队轨）**：每个巡检计划到自身发送时刻生成——窗口内每模板取最近一次成功巡检，精简统计（KPI / 模板得分环比 / 异常 Top / 缺失红标）+ **一次 AI 整体分析**，按计划收件人发送（无附件）。巡检执行由计划保存时自动编排（发送时刻 − 提前量、模板间 2min 错峰）；单次巡检报告已全面去 AI（Zabbix 面板按需分析除外），成功执行不再发任何邮件，仅失败一行提醒（系统设置 `exec_fail_notify=false` 可关）。

**全局综合报告（管理层轨，v1.9.0 起仅周报/月报）**：由独立调度统一生成（`SchedulerService.add_digest_jobs`），在窗口内直聚全部已完成巡检任务，按自然日产出逐日统计序列（每天每模板取最近一次），做一次 AI 趋势分析后发送。每日维度的团队报告由各「汇总分析计划」的计划日报承担，全局不再重复出日报。

| 周期 | 触发时间 | 汇总范围 |
|------|----------|----------|
| 周报 | 每周一 00:30（默认，可在系统设置调整） | 上一完整自然周的逐日直聚序列 |
| 月报 | 每月 1 日 00:30 | 上一完整自然月的逐日直聚序列 |

- **逐日口径**：均分 = 当日每模板最近一次巡检得分平均；问题数 = 当日全部任务的问题结果计数；主机数 = 当日结果集去重主机数；序列只含当天有巡检数据的天（与 v1.8.x「每日日报 → 周/月报」口径一致，升级前后趋势可比）。
- **收件人**：所有启用计划 email 收件人并集去重 + 系统设置「通知配置 → 全局报告补充收件人」（`global_digest_recipients`，管理层补充地址，可选）。
- **AI 降级**：AI 未启用或调用失败时自动回退静态汇总，报告生成与邮件发送不受影响。
- **历史数据**：v1.9.0 前落库的全局日报行保留（可在详情/附件接口按 ID 钻取），但默认列表不再展示；v1.9.0 前周/月报的逐日子报告（child_ids）仅作历史钻取保留。
- **判重依据**：按业务日期 `biz_date`（周/月报 = 周期起始日），库层面有 `UNIQUE(period_type, biz_date, plan_id)` 兜底（全局与计划报告同表不同轨，互不干扰）。

## 预置检查项

- CPU 使用率 / 负载
- 内存使用率 / 可用内存
- 磁盘使用率 / IO
- 网络流量
- PING 丢包率 / 响应时间
- 系统运行时间
- 自定义 Zabbix 监控项

## 智能分析

- **趋势基线**：基于历史数据构建基线，Z-score 异常检测
- **健康度评分**：可配置维度权重，综合评分 0-100
- **偏离告警**：自动标记偏离基线的异常点
