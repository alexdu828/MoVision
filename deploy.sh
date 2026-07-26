#!/usr/bin/env bash
# Zabbix 智能巡检系统 (patrol) 一键部署脚本
# 前置：Docker + docker compose 插件，且同主机已部署 Zabbix 7.4 栈
#       （提供 zabbix74-net 网络、zabbix74-postgres 数据库、zabbix74-web API）。
# 用法：
#   bash deploy.sh            # 自动模式：.env 设了非空 PATROL_REGISTRY 则拉取，否则本地构建
#   bash deploy.sh --build    # 强制本地构建（忽略 PATROL_REGISTRY）
#   bash deploy.sh --no-build # 强制从镜像仓库拉取（需 .env 配置了 PATROL_REGISTRY）
#   bash deploy.sh --no-cache # 本地构建时附加 --no-cache（仅作用于 build，不作用于 up）
#   bash deploy.sh -h|--help  # 查看帮助
# 镜像仓库：在 .env 设置 PATROL_REGISTRY=<前缀，需以 "/" 结尾> 后，自动模式默认改为
#           「拉取」模式（详见 .env.example）。适合「一次性构建 → 推仓库 → 多机/重装直接拉取复用」的场景。
set -euo pipefail

cd "$(dirname "$0")"

COMPOSE_PROJECT="zabbix74-patrol"
NETWORK="zabbix74-net"
NO_CACHE=""
BUILD_MODE="auto"   # auto | build | pull

print_help() {
  cat <<'EOF'
Zabbix 智能巡检 (patrol) 一键部署脚本

用法:
  bash deploy.sh            # 自动模式: .env 设了非空 PATROL_REGISTRY 则拉取，否则本地构建
  bash deploy.sh --build    # 强制本地构建 (忽略 PATROL_REGISTRY)
  bash deploy.sh --no-build # 强制从镜像仓库拉取 (需 .env 配置 PATROL_REGISTRY)
  bash deploy.sh --no-cache # 本地构建时附加 --no-cache (仅作用于 build，不作用于 up)
  bash deploy.sh -h|--help  # 查看本帮助

说明:
  - 自动模式下若 .env 已设非空 PATROL_REGISTRY，默认走「拉取」，不本地构建。
  - 私有仓库需登录: 在 .env 配置 PATROL_REGISTRY_USER/PASSWORD，或在 deploy.sh 固化凭据；脚本会自动 docker login（不回显）。
  - 后端 entrypoint 会自动执行 alembic upgrade head 建表，无需手动操作。
EOF
}

# ── 镜像仓库登录（私有仓库，凭据不可见） ──
# 凭据来源优先级：
#   1) 加密文件：registry.auth.enc（openssl 加密的 user/password）+ registry.key（解密密钥）
#   2) .env 明文：PATROL_REGISTRY_USER / PATROL_REGISTRY_PASSWORD（可选降级）
#   3) 脚本固化常量：REG_USER_FIXED / REG_PASS_FIXED（可选）
#   4) 机器已有 docker login（~/.docker/config.json）
#   5) 均缺 → 明确报错退出（不静默回退本地构建）
# 解密全程走管道，密码不落盘、不回显、不出现在命令行/ps。
REGISTRY_AUTH_FILE="registry.auth.enc"   # 加密凭据文件（可随包分发，已加密）
REGISTRY_KEY_FILE="registry.key"         # 解密密钥文件（须 chmod 600，禁止提交 git）
REG_USER_FIXED=""
REG_PASS_FIXED=""

# 从 .env 读取某个 key 的值（保留首个 = 之后的全部内容，避免值含 = 被截断）
env_get() {
  sed -n "s/^$1=//p" .env 2>/dev/null | head -1
}

# 从加密文件解密出 user/password，写入全局 REG_USER / REG_PASS；不回显、不落盘。
# 返回 0 表示成功取到凭据，1 表示无加密凭据可用。
decrypt_registry_creds() {
  [ -f "$REGISTRY_AUTH_FILE" ] && [ -f "$REGISTRY_KEY_FILE" ] || return 1
  command -v openssl >/dev/null 2>&1 || { echo "错误: 未找到 openssl，无法解密 ${REGISTRY_AUTH_FILE}。" >&2; return 1; }
  local plain
  plain=$(openssl enc -aes-256-cbc -d -pbkdf2 -in "$REGISTRY_AUTH_FILE" -pass file:"$REGISTRY_KEY_FILE" 2>/dev/null) || return 1
  [ -z "$plain" ] && return 1
  REG_USER=$(printf '%s\n' "$plain" | sed -n '1p')
  REG_PASS=$(printf '%s\n' "$plain" | sed -n '2p')
  return 0
}

# 确保私有仓库已登录；全程不回显账号密码。
ensure_registry_login() {
  local reg host user pass cfg
  reg=$(env_get PATROL_REGISTRY)
  [ -z "$reg" ] && return 0            # 无 registry 配置，无需登录（走 build）
  host="${reg%%/*}"
  [ -z "$host" ] && { echo "错误: 无法从 PATROL_REGISTRY 解析仓库地址。" >&2; exit 1; }
  # 1) 加密文件（最高优先级）
  if decrypt_registry_creds; then
    user="$REG_USER"; pass="$REG_PASS"
  else
    # 2) .env 明文
    user=$(env_get PATROL_REGISTRY_USER)
    pass=$(env_get PATROL_REGISTRY_PASSWORD)
    # 3) 脚本固化常量（可选）
    [ -z "$user" ] && user="$REG_USER_FIXED"
    [ -z "$pass" ] && pass="$REG_PASS_FIXED"
  fi
  if [ -n "$user" ] && [ -n "$pass" ]; then
    echo "     自动登录仓库 ${host}（凭据经解密/不回显）..."
    # 密码经 stdin 传入，不出现在命令行参数/ps；脚本全程不打印密码
    printf '%s\n' "$pass" | docker login "$host" -u "$user" --password-stdin >/dev/null 2>&1 \
      || { echo "错误: 自动登录 ${host} 失败，请检查凭据或 ${REGISTRY_KEY_FILE}。" >&2; exit 1; }
    return 0
  fi
  # 4) 机器已登录
  cfg="$HOME/.docker/config.json"
  if [ -f "$cfg" ] && grep -q "\"${host}\"" "$cfg" 2>/dev/null; then
    return 0
  fi
  echo "错误: 私有仓库 ${host} 未登录，且未找到可用凭据。" >&2
  echo "       请放置 ${REGISTRY_AUTH_FILE} + ${REGISTRY_KEY_FILE}，" >&2
  echo "       或在 .env 配置 PATROL_REGISTRY_USER/PASSWORD，或先手动执行: docker login ${host}" >&2
  exit 1
}

for arg in "$@"; do
  case "$arg" in
    --no-cache) NO_CACHE="--no-cache" ;;
    --no-build) BUILD_MODE="pull" ;;
    --build)    BUILD_MODE="build" ;;
    -h|--help)  print_help; exit 0 ;;
    *) echo "未知参数: $arg" >&2; print_help >&2; exit 1 ;;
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
# 首次部署若未设置初始管理员密码，则生成随机强密码并打印，
# 避免仓库种子逻辑（仅在 patrol_users 为空时创建管理员）建出一个空密码、无法登录的账号。
if ! grep -qE '^PATROL_ADMIN_PASSWORD=' .env || \
   [ -z "$(grep -E '^PATROL_ADMIN_PASSWORD=' .env | cut -d= -f2-)" ]; then
  ADMIN_PASS=$(openssl rand -base64 18 2>/dev/null | tr -dc 'A-Za-z0-9' | head -c 16)
  [ -z "$ADMIN_PASS" ] && ADMIN_PASS=$(head -c 12 /dev/urandom | xxd -p | tr -d '\n')
  if grep -qE '^PATROL_ADMIN_PASSWORD=' .env; then
    sed -i.bak -E "s|^PATROL_ADMIN_PASSWORD=.*|PATROL_ADMIN_PASSWORD=${ADMIN_PASS}|" .env && rm -f .env.bak
  else
    printf 'PATROL_ADMIN_PASSWORD=%s\n' "$ADMIN_PASS" >> .env
  fi
  echo "     已生成随机初始管理员密码（请妥善保存，首次登录需强制改密）: ${ADMIN_PASS}"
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
# 解析最终模式（auto: .env 有非空 PATROL_REGISTRY 则拉取，否则本地构建）
FINAL_MODE="$BUILD_MODE"
if [ "$FINAL_MODE" = "auto" ]; then
  if grep -qE '^PATROL_REGISTRY=' .env 2>/dev/null; then
    REG=$(grep -E '^PATROL_REGISTRY=' .env | cut -d= -f2-)
    [ -n "$REG" ] && FINAL_MODE="pull"
  fi
  [ "$FINAL_MODE" = "auto" ] && FINAL_MODE="build"
fi
echo "     部署模式: ${FINAL_MODE}"
if [ "$FINAL_MODE" = "pull" ] && [ -n "$NO_CACHE" ]; then
  echo "     注意: 检测到 PATROL_REGISTRY，本次为「拉取」模式，--no-cache 不生效（仅作用于本地构建）。" >&2
  echo "           如需强制本地重建镜像请用: bash deploy.sh --build --no-cache" >&2
fi
if [ "$FINAL_MODE" = "pull" ]; then
  ensure_registry_login
  echo "     从镜像仓库拉取 patrol-backend / patrol-frontend ..."
  if docker compose pull patrol-backend patrol-frontend; then
    docker compose up -d
  else
    echo "错误: 从仓库拉取镜像失败（网络/鉴权/镜像不存在）。已停止，不回退本地构建。" >&2
    echo "       排查: 确认凭据正确、镜像已 push、网络可达后重试。" >&2
    exit 1
  fi
else
  # build 模式：--no-cache 仅作用于 build（Compose v5 的 up 不支持 --no-cache）
  if [ -n "$NO_CACHE" ]; then
    echo "     强制无缓存重建 (docker compose build --no-cache) ..."
    docker compose build --no-cache patrol-backend patrol-frontend
  else
    docker compose build patrol-backend patrol-frontend
  fi
  docker compose up -d
fi

echo "==> [6/6] 等待后端健康"
HEALTHY=0
for i in $(seq 1 40); do
  status=$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' zabbix-patrol-backend 2>/dev/null || echo "starting")
  if [ "$status" = "healthy" ]; then
    echo "     后端已 healthy。"
    HEALTHY=1
    break
  fi
  echo "     后端状态: ${status} (${i}/40)..."
  sleep 3
done
if [ "$HEALTHY" -ne 1 ]; then
  echo "警告: 后端在超时内未进入 healthy，部署可能未完成。排查: docker compose logs patrol-backend" >&2
  echo "       容器已尝试启动，请确认数据库连通性与 Zabbix API 可达。" >&2
  exit 1
fi

PORT=$(grep -E '^PATROL_PORT=' .env | cut -d= -f2- || true)
PORT=${PORT:-8081}
echo ""
echo "部署完成 ✅"
echo "  前端访问: http://<服务器IP>:${PORT}"
echo "  使用 Zabbix 账号登录；首次使用请在「系统设置」配置 Zabbix API 凭据以启用定时/周期报告。"
echo "  查看日志: docker compose logs -f"
