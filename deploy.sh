#!/usr/bin/env bash
# Zabbix 智能巡检系统 (patrol) 一键部署脚本
# 前置：Docker + docker compose 插件；默认要求同主机已部署 Zabbix 7.4 栈
#       （提供 zabbix74-net 网络、zabbix74-postgres 数据库、zabbix74-web API）。
#       也支持跨机部署：在 .env 设 PATROL_DB_HOST 指向远程 Zabbix PostgreSQL、
#       PATROL_ZABBIX_API_URL 指向远程 Zabbix Web 即可（详见 .env.example / 部署操作指南）。
# 用法：
#   bash deploy.sh            # 自动模式：.env 设了非空 PATROL_REGISTRY 则拉取，否则本地构建
#   bash deploy.sh --build    # 强制本地构建（忽略 PATROL_REGISTRY）
#   bash deploy.sh --no-build # 强制从镜像仓库拉取（需 .env 配置了 PATROL_REGISTRY）
#   bash deploy.sh --no-cache # 本地构建时附加 --no-cache（仅作用于 build，不作用于 up）
#   bash deploy.sh --offline  # 离线模式：不 pull 不 build，直接用已 docker load 的本地镜像启动
#   bash deploy.sh bundle     # 离线部署包：本机构建镜像并导出 patrol-images-<tag>.tar 供生产机加载
#   bash deploy.sh -h|--help  # 查看帮助
# 镜像仓库：在 .env 设置 PATROL_REGISTRY=<前缀，需以 "/" 结尾> 后，自动模式默认改为
#           「拉取」模式（详见 .env.example）。适合「一次性构建 → 推仓库 → 多机/重装直接拉取复用」的场景。
# 离线部署：生产机无外网时，本机执行 `bash deploy.sh bundle` 生成镜像 tar，scp 到目标机
#           `docker load -i patrol-images-<tag>.tar` 后执行 `bash deploy.sh --offline`。
set -euo pipefail

cd "$(dirname "$0")"

COMPOSE_PROJECT="zabbix74-patrol"
NETWORK="zabbix74-net"
NO_CACHE=""
BUILD_MODE="auto"   # auto | build | pull | offline
BUNDLE=0            # 1 = 生成离线镜像包

print_help() {
  cat <<'EOF'
Zabbix 智能巡检 (patrol) 一键部署脚本

用法:
  bash deploy.sh            # 自动模式: .env 设了非空 PATROL_REGISTRY 则拉取，否则本地构建
  bash deploy.sh --build    # 强制本地构建 (忽略 PATROL_REGISTRY)
  bash deploy.sh --no-build # 强制从镜像仓库拉取 (需 .env 配置 PATROL_REGISTRY)
  bash deploy.sh --no-cache # 本地构建时附加 --no-cache (仅作用于 build，不作用于 up)
  bash deploy.sh --offline  # 离线模式: 不 pull 不 build，用已 docker load 的本地镜像启动
  bash deploy.sh bundle     # 生成离线镜像包 patrol-images-<tag>.tar
  bash deploy.sh -h|--help  # 查看本帮助

说明:
  - 自动模式下若 .env 已设非空 PATROL_REGISTRY，默认走「拉取」，不本地构建。
  - 私有仓库需登录: 在 .env 配置 PATROL_REGISTRY_USER/PASSWORD，或使用 registry.auth.enc 加密凭据；
    脚本会自动 docker login（不回显）。
  - 后端 entrypoint 会自动执行 alembic upgrade head 建表，无需手动操作。
  - 离线部署: 生产机无外网时，本机 `bash deploy.sh bundle` 导出镜像 tar，
    传输到目标机 `docker load -i` 后 `bash deploy.sh --offline` 即可，无需访问任何仓库。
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
# 注意：.env 不存在时直接 return 0（空输出），否则 set -o pipefail 下 sed 打开文件失败
# 会让 env_get 返回非 0，进而在 set -e 下误杀调用方（如 bundle 的 resolve_image_names）。
env_get() {
  [ -f .env ] || return 0
  sed -n "s/^$1=//p" .env 2>/dev/null | head -1
}

# env_set KEY VALUE：整行替换/追加 .env 键值。awk 字面量写入（值含 & | \ 等
# sed 特殊字符不损坏）；临时文件 .env.*.tmp 已被 gitignore，中断不残留可提交密钥。
env_set() {
  local key="$1" val="$2"
  if [ -f .env ] && grep -qE "^${key}=" .env; then
    awk -v k="$key" -v v="$val" 'index($0, k "=")==1{if(!done){print k "=" v; done=1}; next} {print}' .env > .env.$$.tmp && mv .env.$$.tmp .env
  else
    printf '%s=%s\n' "$key" "$val" >> .env
  fi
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

# ── 部署前预检：依赖服务 / 端口 / 关键配置 ──
preflight() {
  local PREFLIGHT_WARN=""
  # 1) 数据库 / Zabbix API 连通性检查（支持同机默认与跨机远程两种部署形态）
  local DB_HOST DB_PORT DB_USER DB_NAME DB_PW API_URL
  DB_HOST=$(env_get PATROL_DB_HOST); DB_HOST=${DB_HOST:-zabbix74-postgres}
  DB_PORT=$(env_get PATROL_DB_PORT); DB_PORT=${DB_PORT:-5432}
  DB_USER=$(env_get PATROL_DB_USER); DB_USER=${DB_USER:-zabbix}
  DB_NAME=$(env_get PATROL_DB_NAME); DB_NAME=${DB_NAME:-zabbix}
  DB_PW=$(env_get PATROL_DB_PASSWORD)
  [ -z "$DB_PW" ] && DB_PW=$(env_get POSTGRES_PASSWORD)
  DB_PW=${DB_PW:-zabbix}
  API_URL=$(env_get PATROL_ZABBIX_API_URL); API_URL=${API_URL:-https://zabbix74-web:8443/api_jsonrpc.php}

  if [ "$DB_HOST" = "zabbix74-postgres" ]; then
    # 同机默认：要求 zabbix74-postgres 容器在运行（库与 patrol 同机）
    if docker ps --format '{{.Names}}' 2>/dev/null | grep -qx zabbix74-postgres; then
      echo "     ✓ 同机数据库容器运行中: zabbix74-postgres"
    else
      echo "     ⚠ 警告: 未检测到运行中的 zabbix74-postgres 容器；后端将连不上数据库。"
      echo "       请确认同机 Zabbix 7.4 栈已启动；或显式设置 PATROL_DB_HOST 指向远程库。"
      PREFLIGHT_WARN=1
    fi
  else
    # 远程库：优先用 pg_isready 探测，退化到 TCP 端口探测
    echo "     数据库(DB_HOST=${DB_HOST})非默认，执行远程连通性探测..."
    if command -v pg_isready >/dev/null 2>&1; then
      if pg_isready -h "$DB_HOST" -p "$DB_PORT" >/dev/null 2>&1; then
        echo "     ✓ 远程数据库端口可达: ${DB_HOST}:${DB_PORT}"
      else
        echo "     ⚠ 警告: pg_isready 连接 ${DB_HOST}:${DB_PORT} 失败；后端将无法连库。"
        echo "       请确认远程 Postgres 的 listen_addresses/pg_hba.conf 已放行本机，且网络可达。"
        PREFLIGHT_WARN=1
      fi
    elif (exec 3<>/dev/tcp/"$DB_HOST"/"$DB_PORT") 2>/dev/null; then
      echo "     ✓ 远程数据库端口可达: ${DB_HOST}:${DB_PORT}（未安装 pg_isready，仅测 TCP 端口）"
      exec 3>&- 3<&-
    else
      echo "     ⚠ 警告: 无法连接 ${DB_HOST}:${DB_PORT}（TCP 探测失败）；后端将无法连库。"
      echo "       请确认远程 Postgres 已放行本机、网络可达。"
      PREFLIGHT_WARN=1
    fi
  fi

  # Zabbix API：仅当使用默认同机地址时才要求 zabbix74-web 容器在运行
  if [ "$API_URL" = "https://zabbix74-web:8443/api_jsonrpc.php" ]; then
    if docker ps --format '{{.Names}}' 2>/dev/null | grep -qx zabbix74-web; then
      echo "     ✓ 同机 Zabbix Web 运行中: zabbix74-web"
    else
      echo "     ⚠ 警告: 未检测到运行中的 zabbix74-web 容器；Zabbix API 将不可用（可在系统设置中改用远程地址）。"
      PREFLIGHT_WARN=1
    fi
  else
    echo "     Zabbix API(${API_URL})为远程地址，跳过同机容器检查（请自行确保该地址可达）。"
  fi
  # 2) 前端端口占用
  local PORT
  PORT=$(env_get PATROL_PORT); PORT=${PORT:-8081}
  if command -v ss >/dev/null 2>&1; then
    if ss -ltnH 2>/dev/null | awk '{print $4}' | grep -Eq "[:.]${PORT}\$"; then
      echo "     ⚠ 警告: 主机端口 ${PORT} 已被占用，docker compose up 可能因端口冲突失败。"
      PREFLIGHT_WARN=1
    else
      echo "     ✓ 端口 ${PORT} 空闲"
    fi
  fi
  # 3) 关键配置核对
  local PG CORS API
  PG=$(env_get POSTGRES_PASSWORD); PG=${PG:-zabbix}
  if [ "$PG" = "zabbix" ]; then
    echo "     ⚠ 警告: POSTGRES_PASSWORD 仍是默认 'zabbix'；若 Zabbix 栈使用随机库密码，后端将连不上库。"
    echo "       请编辑 .env 同步真实密码后重跑 deploy.sh。"
    PREFLIGHT_WARN=1
  fi
  CORS=$(env_get PATROL_CORS_ORIGINS); CORS=${CORS:-http://localhost:5173,http://localhost:8080}
  if [[ "$CORS" == *localhost* ]]; then
    echo "     ⚠ 警告: PATROL_CORS_ORIGINS 含 localhost (${CORS})；非本机访问前端会被浏览器 CORS 拦截。"
    echo "       请设为前端实际访问地址，如 http://<服务器IP>:${PORT}。"
    PREFLIGHT_WARN=1
  fi
  echo "     配置核对: Zabbix API=${API_URL}  DB_HOST=${DB_HOST}:${DB_PORT}  PORT=${PORT}"
  if [ -n "$PREFLIGHT_WARN" ]; then
    echo "     预检存在警告（非致命），部署将继续；如确认无误可忽略。"
  fi
}

# 解析镜像全名（用于离线包 / 离线模式校验）
resolve_image_names() {
  local reg tag
  reg=$(env_get PATROL_REGISTRY); reg=${reg:-}
  tag=$(env_get PATROL_TAG); tag=${tag:-latest}
  BACKEND_IMG="${reg}patrol-backend:${tag}"
  FRONTEND_IMG="${reg}patrol-frontend:${tag}"
}

for arg in "$@"; do
  case "$arg" in
    --no-cache) NO_CACHE="--no-cache" ;;
    --no-build) BUILD_MODE="pull" ;;
    --build)    BUILD_MODE="build" ;;
    --offline)  BUILD_MODE="offline" ;;
    bundle)     BUNDLE=1 ;;
    -h|--help)  print_help; exit 0 ;;
    *) echo "未知参数: $arg" >&2; print_help >&2; exit 1 ;;
  esac
done

# ── 离线部署包：构建镜像并导出 tar，供无外网生产机 docker load 后 --offline 部署 ──
if [ "${BUNDLE:-0}" = "1" ]; then
  echo "==> 构建离线部署镜像包"
  docker compose build ${NO_CACHE} patrol-backend patrol-frontend
  resolve_image_names
  tag=$(env_get PATROL_TAG); tag=${tag:-latest}
  OUT="patrol-images-${tag}.tar"
  # 镜像名一致性：PATROL_REGISTRY 非空时 compose 构建出的镜像带 registry 前缀，
  # 而目标机 .env 通常无 registry（--offline 按无前缀名找镜像）。
  # 导出前统一 tag 为无前缀名再 save，保证 load 后 --offline 直接可用。
  reg=$(env_get PATROL_REGISTRY)
  if [ -n "$reg" ]; then
    docker tag "$BACKEND_IMG" "patrol-backend:${tag}"
    docker tag "$FRONTEND_IMG" "patrol-frontend:${tag}"
    docker save -o "$OUT" "patrol-backend:${tag}" "patrol-frontend:${tag}"
  else
    docker save -o "$OUT" "$BACKEND_IMG" "$FRONTEND_IMG"
  fi
  echo "离线包已生成: ${OUT} ($(du -h "$OUT" 2>/dev/null | cut -f1))"
  echo "  传输到目标机: scp ${OUT} user@<目标机>:/path/"
  echo "  目标机加载:   docker load -i ${OUT}"
  echo "  目标机部署:   bash deploy.sh --offline"
  exit 0
fi

echo "==> [1/7] 检查 Docker / Docker Compose"
if ! command -v docker >/dev/null 2>&1; then
  echo "错误: 未找到 docker，请先安装 Docker 与 docker compose 插件。" >&2
  exit 1
fi
if ! docker compose version >/dev/null 2>&1; then
  echo "错误: 未找到 docker compose 插件 (docker compose)。" >&2
  exit 1
fi

echo "==> [2/7] 确保依赖网络 ${NETWORK} 存在"
if docker network inspect "$NETWORK" >/dev/null 2>&1; then
  echo "     网络已存在，跳过创建。"
else
  echo "     网络不存在，正在创建（通常由 Zabbix 7.4 栈提供；独立部署请确认 Postgres/API 可达）..."
  docker network create "$NETWORK"
fi

echo "==> [3/7] 准备 .env"
if [ ! -f .env ]; then
  echo "     .env 不存在，从 .env.example 复制..."
  cp .env.example .env
fi
# 生成强随机 PATROL_JWT_SECRET（缺失/为空/公开示例弱值/过短时强制重写，
# 防止 .env.example 历史弱值或手工误填的短密钥被静默沿用）
_JWT_WEAK="zabbix-patrol-secret-key|zabbix-patrol-secret-key-change-in-production|change-me|changeme|^secret$|please-change-me"
_JWT_EXISTING=$(grep -E '^PATROL_JWT_SECRET=' .env 2>/dev/null | cut -d= -f2- || true)   # 键不存在时 grep rc=1，pipefail 下会误杀
if [ -z "$_JWT_EXISTING" ] || [ "${#_JWT_EXISTING}" -lt 16 ] || echo "$_JWT_EXISTING" | grep -qE "$_JWT_WEAK"; then
  JWT_SECRET=$(openssl rand -hex 32 2>/dev/null || head -c 64 /dev/urandom | xxd -p | tr -d '\n')
  env_set PATROL_JWT_SECRET "$JWT_SECRET"
  if [ -n "$_JWT_EXISTING" ]; then
    echo "     检测到过弱/示例 PATROL_JWT_SECRET，已强制替换为随机密钥（现有会话将失效，需重新登录）。"
  else
    echo "     已生成随机 PATROL_JWT_SECRET。"
  fi
fi
# 首次部署若未设置初始管理员密码，则生成随机强密码，
# 避免仓库种子逻辑（仅在 patrol_users 为空时创建管理员）建出一个空密码、无法登录的账号。
# M8：密码只写入 .env（权限收紧 600）；仅在部署终端（TTY）一次性回显，
# 非交互环境（CI/日志采集/管道重定向）不回显，避免密码进入构建日志。
if ! grep -qE '^PATROL_ADMIN_PASSWORD=' .env || \
   [ -z "$(grep -E '^PATROL_ADMIN_PASSWORD=' .env | cut -d= -f2- || true)" ]; then
  ADMIN_PASS=$(openssl rand -base64 18 2>/dev/null | tr -dc 'A-Za-z0-9' | head -c 16)
  [ -z "$ADMIN_PASS" ] && ADMIN_PASS=$(head -c 12 /dev/urandom | xxd -p | tr -d '\n')
  ADMIN_PASS_GENERATED="$ADMIN_PASS"
  env_set PATROL_ADMIN_PASSWORD "$ADMIN_PASS"
  if [ -t 1 ]; then
    echo "     已生成随机初始管理员密码（仅本次回显，请妥善保存，首次登录需强制改密）: ${ADMIN_PASS}"
  else
    echo "     已生成随机初始管理员密码，写入 .env（PATROL_ADMIN_PASSWORD），首次登录需强制改密。"
  fi
fi
chmod 600 .env 2>/dev/null || true   # M8：.env 含 JWT 密钥/库密码/管理员密码，收紧为仅属主可读写
# POSTGRES_PASSWORD：决定后端连接 Zabbix 库的密码。
# 候选值优先级：① 运行中 zabbix74-postgres 容器环境变量（最准）→ ② Zabbix 栈 .env 文件
#             → ③ .env 已显式配置且非占位默认值 'zabbix' → ④ 默认 'zabbix'。
# 注意：.env.example 模板默认写入的 'zabbix' 是占位符，视为“未真正配置”，
#       仍会优先从运行中容器探测真实库密码，避免模板默认值盖掉真实密码导致连库失败。
# 在交互终端下会提示用户确认/输入真实密码（回车复用候选值），避免默认密码不符。
_pw_existing=$(grep -E '^POSTGRES_PASSWORD=' .env 2>/dev/null | cut -d= -f2-) || true
if [ -z "$_pw_existing" ] || [ "$_pw_existing" = "zabbix" ]; then
  # ① 从运行中 zabbix74-postgres 容器读取真实库密码（最可靠，即运行时实际密码）
  ZPW=$(docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' zabbix74-postgres 2>/dev/null \
        | sed -n 's/^POSTGRES_PASSWORD=//p' | head -1) || true
  if [ -n "$ZPW" ]; then
    echo "     已从运行中 zabbix74-postgres 容器读取数据库密码。"
  else
    # ② 从 Zabbix 栈 .env 文件继承
    ZABBIX_ENV=""
    for f in /opt/zabbix/.env /opt/zabbix/compose/.env ../.env; do
      if [ -f "$f" ] && grep -qE '^POSTGRES_PASSWORD=' "$f"; then
        ZABBIX_ENV="$f"; break
      fi
    done
    if [ -n "$ZABBIX_ENV" ]; then
      ZPW=$(grep -E '^POSTGRES_PASSWORD=' "$ZABBIX_ENV" | cut -d= -f2-) || true
      echo "     已从 ${ZABBIX_ENV} 继承 POSTGRES_PASSWORD。"
    else
      ZPW="zabbix"
      echo "     未检测到 Zabbix 库密码，暂用默认 'zabbix'（如不符请下方手动输入）。"
    fi
  fi
  # 交互终端：提示确认/输入（回车复用候选值；非 TTY 场景自动复用候选值）。
  # 不回显候选密码明文（部署日志/终端留痕风险），输入亦不回显。
  if [ -t 0 ]; then
    printf '     请输入 Zabbix 数据库(zabbix 用户)密码 [回车复用已有候选值，输入不回显]: ' >/dev/tty
    read -rs _pw_input </dev/tty || _pw_input=""
    printf '\n' >/dev/tty
    [ -n "$_pw_input" ] && ZPW="$_pw_input"
  fi
  env_set POSTGRES_PASSWORD "$ZPW"
  echo "     POSTGRES_PASSWORD 已写入 .env。"
else
  ZPW="$_pw_existing"
  echo "     使用 .env 中已显式配置的 POSTGRES_PASSWORD。"
fi
# 清理 macOS 拷贝（tar/scp/rsync）可能带入的 AppleDouble 资源叉文件（._*）与 .DS_Store，
# 避免其进入 docker build 上下文后，前端 COPY 或后端 alembic 加载 ._* 文件时报错/null bytes。
# （前端 Dockerfile 内另有同样兜底；此处提前清理整个项目目录，双保险。）
echo "     清理 macOS 资源叉文件（._* / .DS_Store）..."
find . -name '._*' -delete 2>/dev/null || true
find . -name '.DS_Store' -delete 2>/dev/null || true

echo "==> [4/7] 部署前预检（preflight）"
preflight

echo "==> [5/7] 清理跨项目同名孤儿容器（避免 up 时 Conflict，见 SKILL.md ⑧）"
for c in zabbix-patrol-backend zabbix-patrol-frontend; do
  if docker ps -a --format '{{.Names}}' | grep -qx "$c"; then
    proj=$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project"}}' "$c" 2>/dev/null || true)
    if [ "$proj" != "$COMPOSE_PROJECT" ]; then
      echo "     移除孤儿容器 $c (project=${proj:-未知})"
      docker rm -f "$c"
    fi
  fi
done

echo "==> [6/7] 构建 / 拉取 / 离线启动服务"
# 后端 entrypoint.sh 会自动执行 alembic upgrade head，无需手动建表
# 解析最终模式（auto: .env 有非空 PATROL_REGISTRY 则拉取，否则本地构建）
FINAL_MODE="$BUILD_MODE"
if [ "$FINAL_MODE" = "auto" ]; then
  if grep -qE '^PATROL_REGISTRY=' .env 2>/dev/null; then
    REG=$(grep -E '^PATROL_REGISTRY=' .env | cut -d= -f2- || true)
    [ -n "$REG" ] && FINAL_MODE="pull"
  fi
  [ "$FINAL_MODE" = "auto" ] && FINAL_MODE="build"
fi
echo "     部署模式: ${FINAL_MODE}"
if [ "$FINAL_MODE" = "pull" ] && [ -n "$NO_CACHE" ]; then
  echo "     注意: 检测到 PATROL_REGISTRY，本次为「拉取」模式，--no-cache 不生效（仅作用于本地构建）。" >&2
  echo "           如需强制本地重建镜像请用: bash deploy.sh --build --no-cache" >&2
fi
if [ "$FINAL_MODE" = "offline" ]; then
  # 离线模式：不 pull 不 build，直接使用已 docker load 到本地的镜像启动（适合无外网生产机）
  resolve_image_names
  echo "     离线模式：校验本地已加载镜像 ..."
  for img in "$BACKEND_IMG" "$FRONTEND_IMG"; do
    if ! docker image inspect "$img" >/dev/null 2>&1; then
      echo "错误: 本地未找到镜像 ${img}。" >&2
      echo "       请先执行: docker load -i patrol-images-<tag>.tar，再 bash deploy.sh --offline" >&2
      exit 1
    fi
  done
  echo "     直接使用已加载镜像启动（不 pull 不 build）..."
  docker compose up -d
elif [ "$FINAL_MODE" = "pull" ]; then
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

echo "==> [7/7] 等待后端健康（最多 40 次轮询，每次 3 秒）"
HEALTHY=0
for i in $(seq 1 40); do
  # 检测容器是否在崩溃循环（反复重启），提前失败并给出明确原因，避免海量重复报错刷屏
  rc=$(docker inspect -f '{{.RestartCount}}' zabbix-patrol-backend 2>/dev/null || echo 0)
  state=$(docker inspect -f '{{.State.Status}}' zabbix-patrol-backend 2>/dev/null || echo unknown)
  if [ "${rc:-0}" -ge 3 ] || [ "$state" = "restarting" ]; then
    echo "错误: 后端容器反复重启（RestartCount=${rc}），部署失败。" >&2
    echo "       最常见原因：POSTGRES_PASSWORD 与 Zabbix 库密码不符，或 Zabbix API 不可达。" >&2
    echo "       请修正 .env 中的 POSTGRES_PASSWORD 后执行: docker compose up -d" >&2
    echo "       查看日志: docker compose logs --tail=50 patrol-backend" >&2
    exit 1
  fi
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
ADMIN_USER=$(env_get PATROL_ADMIN_USER); ADMIN_USER=${ADMIN_USER:-admin}
# 探测服务器对外 IP，用于直接给出可访问的前端地址；探测失败回退占位符让用户自行替换
detect_host_ip() {
  local ip=""
  if command -v ip >/dev/null 2>&1; then
    ip=$(ip route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="src"){print $(i+1); exit}}')
  fi
  if [ -z "$ip" ] && command -v hostname >/dev/null 2>&1; then
    ip=$(hostname -I 2>/dev/null | awk '{print $1}')
  fi
  echo "$ip"
}
SERVER_IP=$(detect_host_ip)
[ -z "$SERVER_IP" ] && SERVER_IP="<服务器IP>"
echo ""
echo "部署完成 ✅"
echo "  前端访问: http://${SERVER_IP}:${PORT}"
# M8：密码仅在部署终端（TTY）回显一次；非交互环境落到 .env 指引，不进日志
if [ -n "${ADMIN_PASS_GENERATED:-}" ] && [ -t 1 ]; then
  echo "  初始管理员账号: ${ADMIN_USER} / 密码: ${ADMIN_PASS_GENERATED}（请妥善保存，首次登录需强制改密）"
else
  echo "  初始管理员账号: ${ADMIN_USER}（密码见 .env 中 PATROL_ADMIN_PASSWORD，首次登录需强制改密）"
fi
echo "  首次使用请在「系统设置」完成配置："
echo "    ① Zabbix 连接：支持 账号密码 或 Zabbix API 凭据 两种方式"
echo "    ② 邮箱（SMTP）：用于发送巡检报告"
echo "    ③ 如需启用 AI 报告：额外配置 AI 提供商"
echo "  查看日志: docker compose logs -f"
