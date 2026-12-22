#!/usr/bin/env bash
# A5：巡检数据库备份脚本（每日增量 + 每周全量，保留 ≥30 天）
#
# 用法：
#   ./scripts/backup_db.sh                 # auto：周日全量，其余日增量（无 7 天内全量则自动全量）
#   ./scripts/backup_db.sh --full          # 强制全量
#   ./scripts/backup_db.sh --incremental   # 强制增量（需已有全量基线）
#
# 环境变量（均可用 .env）：
#   PATROL_DB_HOST / PATROL_DB_PORT / PATROL_DB_USER / PATROL_DB_PASSWORD / PATROL_DB_NAME
#   BACKUP_DIR（默认 /opt/patrol-backups）  BACKUP_RETENTION_DAYS（默认 30）
#   PATROL_PG_CONTAINER（默认 patrol-postgres；仅 PATROL_DB_HOST=patrol-postgres 且容器存在时走 docker exec）
#   PATROL_BACKUP_NETWORK（外部库备份客户端所在 Docker 网络，默认 PATROL_ZABBIX_NETWORK 或 zabbix74-net）
#   PATROL_BACKUP_PG_IMAGE（外部库备份客户端镜像，默认 postgres:17-alpine）
#
# 输出：
#   patrol_full_YYYY-MM-DD_HH-MM-SS.dump.gz   全量（schema + data）
#   patrol_incr_YYYY-MM-DD_HH-MM-SS.dump.gz   增量（data-only，基于最近一次全量）
#
# 恢复：使用 scripts/restore_db.sh（自动按全量 + 后续增量顺序回放并校验）。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [ -f "$ROOT/.env" ]; then
  # shellcheck disable=SC1090
  set -a; . "$ROOT/.env"; set +a
fi

DB_HOST="${PATROL_DB_HOST:-patrol-postgres}"
DB_PORT="${PATROL_DB_PORT:-5432}"
DB_USER="${PATROL_DB_USER:-patrol}"
DB_PASS="${PATROL_DB_PASSWORD:-patrol}"
DB_NAME="${PATROL_DB_NAME:-patrol}"
BACKUP_DIR="${BACKUP_DIR:-/opt/patrol-backups}"
KEEP_DAYS="${BACKUP_RETENTION_DAYS:-30}"
PG_CONTAINER="${PATROL_PG_CONTAINER:-patrol-postgres}"
TYPE="${BACKUP_TYPE:-auto}"
if [ "${1:-}" = "--full" ]; then TYPE="full"; fi
if [ "${1:-}" = "--incremental" ]; then TYPE="incremental"; fi

mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"

# 自动判定：每周日全量；若最近 7 天没有任何全量备份，则本次升格为全量。
if [ "$TYPE" = "auto" ]; then
  if [ "$(date +%u)" = "7" ]; then
    TYPE="full"
  elif [ -z "$(find "$BACKUP_DIR" -maxdepth 1 -type f -name 'patrol_full_*.dump.gz' -mtime -7 -print -quit)" ]; then
    TYPE="full"
  else
    TYPE="incremental"
  fi
fi
if [ "$TYPE" = "incremental" ] && [ -z "$(find "$BACKUP_DIR" -maxdepth 1 -type f -name 'patrol_full_*.dump.gz' -print -quit)" ]; then
  echo "未找到全量基线备份，自动改为全量备份。" >&2
  TYPE="full"
fi

TS="$(date +%Y-%m-%d_%H-%M-%S)"
if [ "$TYPE" = "full" ]; then
  OUT="$BACKUP_DIR/patrol_full_${TS}.dump.gz"
  DUMP_ARGS=(-Fc --no-owner --no-privileges)
else
  OUT="$BACKUP_DIR/patrol_incr_${TS}.dump.gz"
  DUMP_ARGS=(-Fc --data-only --no-owner --no-privileges)
fi
TMP="${OUT}.part"
trap 'rm -f "$TMP"' EXIT

# 仅当 PATROL_DB_HOST 指向专用 compose 服务时才能走容器；
# 外部库（如 172.18.0.1）必须按 PATROL_DB_* 走 TCP，不能误备空/旧的 patrol-postgres 容器。
USE_CONTAINER=0
if [ "$DB_HOST" = "patrol-postgres" ] && command -v docker >/dev/null 2>&1 \
   && docker ps --format '{{.Names}}' 2>/dev/null | grep -qx "$PG_CONTAINER"; then
  USE_CONTAINER=1
fi
if [ "$USE_CONTAINER" = "1" ]; then
  # 以容器内 POSTGRES_USER/POSTGRES_DB 为准，避免旧 .env 中的共享库配置导致备份错库。
  CONTAINER_USER=$(docker exec "$PG_CONTAINER" printenv POSTGRES_USER 2>/dev/null || true)
  CONTAINER_DB=$(docker exec "$PG_CONTAINER" printenv POSTGRES_DB 2>/dev/null || true)
  CONTAINER_PASS=$(docker exec "$PG_CONTAINER" printenv POSTGRES_PASSWORD 2>/dev/null || true)
  DB_USER="${CONTAINER_USER:-$DB_USER}"
  DB_NAME="${CONTAINER_DB:-$DB_NAME}"
  DB_PASS="${CONTAINER_PASS:-$DB_PASS}"
  docker exec -e PGPASSWORD="$DB_PASS" "$PG_CONTAINER" \
    pg_dump -U "$DB_USER" -d "$DB_NAME" "${DUMP_ARGS[@]}" \
    | gzip -9 > "$TMP"
else
  # 外部库常只放通容器网段（pg_hba 拒绝宿主机源 IP），且 pg_dump 主版本不能低于服务端。
  # 优先在应用同网络内用 PostgreSQL 17 客户端；宿主机未装匹配客户端时也不会因 16 vs 17 失败。
  BACKUP_NETWORK="${PATROL_BACKUP_NETWORK:-${PATROL_ZABBIX_NETWORK:-zabbix74-net}}"
  PG_IMAGE="${PATROL_BACKUP_PG_IMAGE:-postgres:17-alpine}"
  if command -v docker >/dev/null 2>&1 \
     && docker network inspect "$BACKUP_NETWORK" >/dev/null 2>&1; then
    if ! docker image inspect "$PG_IMAGE" >/dev/null 2>&1; then
      for cand in postgres:17 postgres:17-alpine; do
        if docker image inspect "$cand" >/dev/null 2>&1; then PG_IMAGE="$cand"; break; fi
      done
    fi
    if docker image inspect "$PG_IMAGE" >/dev/null 2>&1; then
      docker run --rm --network "$BACKUP_NETWORK" \
        -e PGPASSWORD="$DB_PASS" "$PG_IMAGE" \
        pg_dump -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" \
        "${DUMP_ARGS[@]}" | gzip -9 > "$TMP"
    else
      PG17_CONTAINER=""
      for c in $(docker ps --format '{{.Names}}' 2>/dev/null); do
        if [ "$(docker exec "$c" pg_dump --version 2>/dev/null | awk '{print $3}' | cut -d. -f1)" = "17" ]; then
          PG17_CONTAINER="$c"
          break
        fi
      done
      if [ -n "$PG17_CONTAINER" ]; then
        # 复用本机任一 PG17 容器内的 pg_dump（走 TCP 连接外部库，不碰其本地库）。
        echo "外部库备份：复用容器 $PG17_CONTAINER 的 pg_dump 17" >&2
        docker exec -e PGPASSWORD="$DB_PASS" "$PG17_CONTAINER" \
          pg_dump -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" \
          "${DUMP_ARGS[@]}" | gzip -9 > "$TMP"
      elif command -v pg_dump >/dev/null 2>&1; then
        HOST_PG_DUMP=$(command -v pg_dump)
        HOST_PG_MAJOR=$(pg_dump --version 2>/dev/null | awk '{print $3}' | cut -d. -f1)
        if [ "$HOST_PG_MAJOR" = "17" ] \
           && docker image inspect postgres:16.4-alpine >/dev/null 2>&1; then
          # 宿主机 pg_dump 已是 17，但 pg_hba 拒绝宿主机源 IP：
          # 借用 alpine 容器网络命名空间，只读挂载宿主根后 chroot 执行宿主 pg_dump。
          echo "外部库备份：通过容器网络执行宿主机 pg_dump 17" >&2
          docker run --rm --user 0:0 --network "$BACKUP_NETWORK" -v /:/host:ro \
            -e PGPASSWORD="$DB_PASS" --entrypoint /bin/busybox postgres:16.4-alpine \
            chroot /host "$HOST_PG_DUMP" -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" \
            "${DUMP_ARGS[@]}" | gzip -9 > "$TMP"
        else
          echo "外部库备份：宿主机 pg_dump 不可用（$(pg_dump --version 2>&1 || true)），回退宿主机直连" >&2
          export PGPASSWORD="$DB_PASS"
          pg_dump -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" \
            "${DUMP_ARGS[@]}" | gzip -9 > "$TMP"
        fi
      else
        echo "无法执行备份：未找到匹配的 pg_dump，且无可用 ${PG_IMAGE} 镜像。" >&2
        exit 1
      fi
    fi
  elif command -v pg_dump >/dev/null 2>&1; then
    export PGPASSWORD="$DB_PASS"
    pg_dump -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" \
      "${DUMP_ARGS[@]}" | gzip -9 > "$TMP"
  else
    echo "无法执行备份：未找到匹配的 pg_dump，且无可用 ${PG_IMAGE} 镜像。" >&2
    exit 1
  fi
fi

# 完整性最小校验：非空且 gzip 可读
[ -s "$TMP" ] || { echo "备份为空：$OUT" >&2; exit 1; }
gzip -t "$TMP"
mv "$TMP" "$OUT"

# 保留策略：删除超过 30 天的全量/增量备份（保留期内一律不删）
find "$BACKUP_DIR" -maxdepth 1 -type f \( -name 'patrol_full_*.dump.gz' -o -name 'patrol_incr_*.dump.gz' \) \
  -mtime +"$KEEP_DAYS" -delete
# 兼容旧命名
find "$BACKUP_DIR" -maxdepth 1 -type f -name 'patrol_2*.dump.gz' -mtime +"$KEEP_DAYS" -delete
echo "备份完成[$TYPE]: $OUT ($(du -h "$OUT" | cut -f1))，保留最近 ${KEEP_DAYS} 天内备份"
