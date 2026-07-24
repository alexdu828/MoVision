#!/usr/bin/env bash
# Zabbix 智能巡检系统 (patrol) 一键部署脚本
# 前置：Docker + docker compose 插件，且同主机已部署 Zabbix 7.4 栈
#       （提供 zabbix74-net 网络、zabbix74-postgres 数据库、zabbix74-web API）。
# 用法：
#   bash deploy.sh            # 默认：本地构建并启动（含自动建表）
#   bash deploy.sh --no-cache # 前端强制 --no-cache 重建（纯前端代码热更时用）
#   bash deploy.sh --no-build # 强制从镜像仓库拉取（需 .env 配置了 PATROL_REGISTRY）
#   bash deploy.sh --build    # 强制本地构建（忽略 PATROL_REGISTRY）
# 镜像仓库：在 .env 设置 PATROL_REGISTRY=<前缀，需以 "/" 结尾> 后，deploy.sh 默认改为
#           「拉取」模式，不再本地构建（详见 .env.example）。首次推送镜像到仓库的方法
#           见 README。适合「一次性构建 → 推仓库 → 多机/重装直接拉取复用」的场景。
set -euo pipefail

cd "$(dirname "$0")"

COMPOSE_PROJECT="zabbix74-patrol"
NETWORK="zabbix74-net"
NO_CACHE=""
BUILD_MODE="auto"   # auto | build | pull
for arg in "$@"; do
  case "$arg" in
    --no-cache) NO_CACHE="--no-cache" ;;
    --no-build) BUILD_MODE="pull" ;;
    --build)    BUILD_MODE="build" ;;
    *) echo "未知参数: $arg" >&2; exit 1 ;;
  esac
done

echo "==> [1/6] 检查 Docker / Docker Compose"
if ! command -v docker >/dev/null 2>&1; then
  echo "错误: 未找到 docker，请先安装 Docker 与 docker compose 插件。" >&2
  exit 1
fi
if ! docker compose version >/dev/null 2>&1; then
  echo "错误: 未找到 docker compose 插件 (docker compose)。" >&2
  exit 1
fi

echo "==> [2/6] 确保依赖网络 ${NETWORK} 存在"
if docker network inspect "$NETWORK" >/dev/null 2>&1; then
  echo "     网络已存在，跳过创建。"
else
  echo "     网络不存在，正在创建（通常由 Zabbix 7.4 栈提供；独立部署请确认 Postgres/API 可达）..."
  docker network create "$NETWORK"
fi

echo "==> [3/6] 准备 .env"
if [ ! -f .env ]; then
  echo "     .env 不存在，从 .env.example 复制..."
  cp .env.example .env
fi
# 生成强随机 PATROL_JWT_SECRET（若缺失或为空）
if ! grep -qE '^PATROL_JWT_SECRET=' .env || \
   [ -z "$(grep -E '^PATROL_JWT_SECRET=' .env | cut -d= -f2-)" ]; then
  JWT_SECRET=$(openssl rand -hex 32 2>/dev/null || head -c 64 /dev/urandom | xxd -p | tr -d '\n')
  if grep -qE '^PATROL_JWT_SECRET=' .env; then
    sed -i.bak -E "s|^PATROL_JWT_SECRET=.*|PATROL_JWT_SECRET=${JWT_SECRET}|" .env && rm -f .env.bak
  else
    printf 'PATROL_JWT_SECRET=%s\n' "$JWT_SECRET" >> .env
  fi
  echo "     已生成随机 PATROL_JWT_SECRET。"
fi
# POSTGRES_PASSWORD 缺失时，尝试从同机 Zabbix 栈 .env 继承，否则提示默认
if ! grep -qE '^POSTGRES_PASSWORD=' .env || \
   [ -z "$(grep -E '^POSTGRES_PASSWORD=' .env | cut -d= -f2-)" ]; then
  ZABBIX_ENV=""
  for f in /opt/zabbix/.env /opt/zabbix/compose/.env ../.env; do
    if [ -f "$f" ] && grep -qE '^POSTGRES_PASSWORD=' "$f"; then
      ZABBIX_ENV="$f"
      break
    fi
  done
  if [ -n "$ZABBIX_ENV" ]; then
    ZPW=$(grep -E '^POSTGRES_PASSWORD=' "$ZABBIX_ENV" | cut -d= -f2-)
    if grep -qE '^POSTGRES_PASSWORD=' .env; then
      sed -i.bak -E "s|^POSTGRES_PASSWORD=.*|POSTGRES_PASSWORD=${ZPW}|" .env && rm -f .env.bak
    else
      printf 'POSTGRES_PASSWORD=%s\n' "$ZPW" >> .env
    fi
    echo "     已从 ${ZABBIX_ENV} 继承 POSTGRES_PASSWORD。"
  else
    echo "     注意: .env 未设置 POSTGRES_PASSWORD，将使用默认 'zabbix'。"
    echo "           若 Zabbix 栈使用了随机数据库密码，请手动同步，否则后端无法连接数据库。"
  fi
fi

echo "==> [4/6] 清理跨项目同名孤儿容器（避免 up 时 Conflict，见 SKILL.md ⑧）"
for c in zabbix-patrol-backend zabbix-patrol-frontend; do
  if docker ps -a --format '{{.Names}}' | grep -qx "$c"; then
    proj=$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project"}}' "$c" 2>/dev/null || true)
    if [ "$proj" != "$COMPOSE_PROJECT" ]; then
      echo "     移除孤儿容器 $c (project=${proj:-未知})"
      docker rm -f "$c"
    fi
  fi
done

echo "==> [5/6] 构建 / 拉取并启动服务"
# 后端 entrypoint.sh 会自动执行 alembic upgrade head，无需手动建表
# 构建模式决策：auto 时若 .env 配置了 PATROL_REGISTRY 则走「拉取」，否则本地构建
if [ "$BUILD_MODE" = "auto" ] && grep -qE '^PATROL_REGISTRY=' .env 2>/dev/null; then
  REG=$(grep -E '^PATROL_REGISTRY=' .env | cut -d= -f2-)
  if [ -n "$REG" ]; then BUILD_MODE="pull"; fi
fi
if [ "$BUILD_MODE" = "pull" ]; then
  echo "     检测到 PATROL_REGISTRY，优先从镜像仓库拉取（不再本地构建）..."
  if docker compose pull patrol-backend patrol-frontend; then
    docker compose up -d
  else
    echo "     拉取失败，回退到本地构建。" >&2
    docker compose up -d --build ${NO_CACHE}
  fi
else
  docker compose up -d --build ${NO_CACHE}
fi

echo "==> [6/6] 等待后端健康"
for i in $(seq 1 40); do
  status=$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' zabbix-patrol-backend 2>/dev/null || echo "starting")
  if [ "$status" = "healthy" ]; then
    echo "     后端已 healthy。"
    break
  fi
  echo "     后端状态: ${status} (${i}/40)..."
  sleep 3
done

PORT=$(grep -E '^PATROL_PORT=' .env | cut -d= -f2- || true)
PORT=${PORT:-8081}
echo ""
echo "部署完成 ✅"
echo "  前端访问: http://<服务器IP>:${PORT}"
echo "  使用 Zabbix 账号登录；首次使用请在「系统设置」配置 Zabbix API 凭据以启用定时/周期报告。"
echo "  查看日志: docker compose logs -f"
