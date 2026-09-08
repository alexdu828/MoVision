# Zabbix 智能巡检系统 (Patrol)

> 当前版本：**v1.4.0** — 变更记录见 [docs/CHANGELOG.md](docs/CHANGELOG.md)。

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
│   ├── migrations/           # Alembic 数据库迁移
│   └── Dockerfile
├── frontend/         # Vue3 + Element Plus 前端
│   └── Dockerfile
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

> 已推送版本：`baimoinfo_docker_repo/patrol-backend:latest`、`baimoinfo_docker_repo/patrol-frontend:latest`（北京 ACR）。`deploy.sh` 支持 `--build` / `--no-build`（=`--pull`）/`--no-cache` 参数覆盖默认行为。

### 数据库迁移

后端 `entrypoint.sh` 在启动时已自动执行 `alembic upgrade head`，无需手动建表。

> 已知迁移基线缺陷已修复：原 `0001` 迁移漏建 `patrol_periodic_reports` / `patrol_periodic_report_tasks` / `patrol_settings` / `patrol_login_logs` / `patrol_inspection_suggestions` 五张表，且 `patrol_schedule_jobs` 缺 `notify_method` 等列，导致 `alembic upgrade head` 在 `0004`/`0005` 报错。现已在 `0001` 补齐（详见 `backend/migrations/versions/0001_create_patrol_tables.py`）。**全新数据库**直接 `bash deploy.sh` 即可；若旧库已部分建表，请先 `DROP` 所有 `patrol_*` 表与 `alembic_version` 再重建。
>
> 方向B 本地账号体系：新增迁移 `0007_local_auth`，为 `patrol_users` 增补 `password_hash` / `password_version` / `must_change_password` / `is_active` 字段并新建 `patrol_audit_logs` 审计日志表。后端 `entrypoint.sh` 启动时的 `alembic upgrade head` 会自动应用。**注意**：若 `patrol_users` 已存在旧账号（如旧模型的 `Admin`），种子不会触发，需在库内为该账号设置 `password_hash` 并置 `is_active=1`、`must_change_password=1` 后才能登录（首登强制改密）。
>
> **v1.3.0 综合报告重构（含不兼容变更）**：迁移 `0010_add_digest_reports` 新建 `patrol_digest_reports` 综合报告表，并**删除废弃的 `patrol_periodic_reports` 配置表**（旧配置数据随表移除，升级前务必先备份 `patrol_*` 表）。迁移 `0011_add_digest_biz_date` 为综合报告新增 `biz_date` 业务日期列并加 `UNIQUE(period_type, biz_date)` 唯一约束；升级时会自动回填历史数据并去重（同一业务日期仅保留 id 最大的一条），无需手工清理。迁移 `0012_add_category_json` 为综合报告新增 `category_json` 分类分析数据列（纯增量，无数据风险）。

### 本地开发

```bash
# 后端
cd backend
cp .env.example .env
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000

# 前端
cd frontend
npm install
npm run dev
```

## 功能模块

| 模块 | 功能 |
|------|------|
| **巡检概览** | 健康度评分总览、趋势图、快速执行巡检 |
| **巡检模板** | 定义检查项、目标主机组、阈值、评分权重 |
| **巡检记录** | 查看历史巡检结果、导出 HTML/PDF/JSON 报告、勾选批量导出 zip / 批量删除 |
| **定时任务** | Cron 表达式配置定时巡检 |
| **综合报告** | 日报/周报/月报三级汇总，AI 综合分析与趋势分析，合并发送一封邮件（子报告作 HTML 附件） |
| **系统设置** | 通知渠道配置（企业微信/钉钉/邮件） |

### 综合报告机制

综合报告由独立的日终/周末/月末调度统一生成（`SchedulerService.add_digest_jobs`），与单次巡检执行解耦，避免每执行一次巡检就重复发送：

| 周期 | 触发时间 | 汇总范围 |
|------|----------|----------|
| 日报 | 每天 23:55 | 当天所有启用 daily 巡检计划的子日报统计 |
| 周报 | 每周一 00:30 | 上一个完整自然周的所有综合日报 |
| 月报 | 每月 1 日 00:30 | 上一个完整自然月的所有综合日报 |

- **收件人**：所有参与巡检计划的 `notify_target` 合并去重，沿用定时任务现有配置，无需额外配置。
- **AI 降级**：AI 未启用或调用失败时自动回退静态汇总，报告生成与邮件发送不受影响。
- **分类分析**：每份日报生成时跨计划聚合全部巡检结果，按「基础设施 / 服务可用性 / 容量风险」三维度输出得分、严重度分布、关注主机与突出问题（落库 `category_json`）；独立于 AI，AI 不可用时分类数据仍完整展示，聚合失败时自动降级不影响主流程。
- **判重依据**：按业务日期 `biz_date`（日报 = 触发日，周/月报 = 周期起始日），库层面有 `UNIQUE(period_type, biz_date)` 兜底；因此 AI 分析耗时跨过零点也不会重复生成或漏生成。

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
