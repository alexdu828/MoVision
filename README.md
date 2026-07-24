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
# 1. 一键部署（与 Zabbix 一起）
docker compose -f docker-compose.yml up -d

# 2. 访问前端
# http://<服务器IP>:8081
# 使用 Zabbix 账号登录
```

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
