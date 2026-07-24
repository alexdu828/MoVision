# Zabbix 智能巡检系统 (Patrol)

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
# 使用 Zabbix 账号登录；首次使用请在「系统设置」配置 Zabbix API 凭据
```

> `deploy.sh` 会：检测/创建依赖网络 → 生成随机 `PATROL_JWT_SECRET` → 尝试继承同机 Zabbix 栈的 `POSTGRES_PASSWORD` → 清理跨项目孤儿容器 → `docker compose up -d --build` → 等待后端 `healthy`。后端 `entrypoint.sh` 在启动时已自动执行 `alembic upgrade head`，无需手动建表。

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
| **巡检记录** | 查看历史巡检结果、导出 HTML/JSON 报告 |
| **定时任务** | Cron 表达式配置定时巡检 |
| **系统设置** | 通知渠道配置（企业微信/钉钉/邮件） |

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
