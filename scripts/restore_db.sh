#!/usr/bin/env bash
# A5：巡检数据库恢复 / 恢复演练脚本
#
# 用法：
#   ./scripts/restore_db.sh --drill [--backup latest]   # 恢复到临时库校验后自动删除（演练）
#   ./scripts/restore_db.sh --restore <full.dump.gz> [--target-db patrol]  # 恢复到目标库（危险，先停服务）
#
# 说明：
#   - 恢复按「全量基线 + 该基线之后的所有增量」顺序回放。
#   - 演练模式创建临时库 patrol_restore_drill_<ts>，校验表数量与 patrol_users 行数，不触碰生产库。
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
PG_CONTAINER="${PATROL_PG_CONTAINER:-patrol-postgres}"

# 仅专用 compose 服务且容器在运行时走 docker exec；外部库按 PATROL_DB_* 走 TCP。
USE_CONTAINER=0
if [ "$DB_HOST" = "patrol-postgres" ] && command -v docker >/dev/null 2>&1 \
   && docker ps --format '{{.Names}}' 2>/dev/null | grep -qx "$PG_CONTAINER"; then
  USE_CONTAINER=1
fi
PG_IMAGE="${PATROL_BACKUP_PG_IMAGE:-postgres:17-alpine}"
PG_NETWORK="${PATROL_BACKUP_NETWORK:-${PATROL_ZABBIX_NETWORK:-zabbix74-net}}"

MODE="${1:-}"
FULL_FILE=""
TARGET_DB=""
RESTORE_POS=""
if [ "$MODE" = "--restore" ]; then RESTORE_POS="${2:-}"; fi
shift || true
if [ "$MODE" = "--restore" ] && [ -n "$RESTORE_POS" ]; then shift || true; fi
while [ $# -gt 0 ]; do
  case "$1" in
    --backup) FULL_FILE="${2:-}"; shift 2 ;;
    --target-db) TARGET_DB="${2:-}"; shift 2 ;;
    *) echo "未知参数: $1" >&2; exit 2 ;;
  esac
done

run_pg() {
  # $1 = database, 其余为命令
  local db="$1"; shift
  if [ "$USE_CONTAINER" = "1" ]; then
    docker exec -e PGPASSWORD="$DB_PASS" "$PG_CONTAINER" "$@"
  else
    PGPASSWORD="$DB_PASS" "$@"
  fi
}

psql_cmd() {
  local db="$1"; shift
  if [ "$USE_CONTAINER" = "1" ]; then
    docker exec -e PGPASSWORD="$DB_PASS" "$PG_CONTAINER" psql -U "$DB_USER" -d "$db" "$@"
  elif command -v docker >/dev/null 2>&1 \
       && docker network inspect "$PG_NETWORK" >/dev/null 2>&1 \
       && docker image inspect "$PG_IMAGE" >/dev/null 2>&1; then
    docker run --rm --network "$PG_NETWORK" -e PGPASSWORD="$DB_PASS" "$PG_IMAGE" \
      psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$db" "$@"
  elif command -v psql >/dev/null 2>&1; then
    PGPASSWORD="$DB_PASS" psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$db" "$@"
  else
    echo "无法连接数据库：未找到 psql，且无可用 postgres 镜像/网络。" >&2
    return 1
  fi
}

pg_restore_pipe() {
  local db="$1" file="$2"; shift 2
  if [ "$USE_CONTAINER" = "1" ]; then
    gunzip -c "$file" | docker exec -i -e PGPASSWORD="$DB_PASS" "$PG_CONTAINER" \
      pg_restore -U "$DB_USER" -d "$db" --no-owner --no-privileges "$@"
  elif command -v docker >/dev/null 2>&1 \
       && docker network inspect "$PG_NETWORK" >/dev/null 2>&1 \
       && docker image inspect "$PG_IMAGE" >/dev/null 2>&1; then
    gunzip -c "$file" | docker run --rm --network "$PG_NETWORK" -i -e PGPASSWORD="$DB_PASS" "$PG_IMAGE" \
      pg_restore -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$db" --no-owner --no-privileges "$@"
  elif command -v pg_restore >/dev/null 2>&1; then
    gunzip -c "$file" | PGPASSWORD="$DB_PASS" pg_restore -h "$DB_HOST" -p "$DB_PORT" \
      -U "$DB_USER" -d "$db" --no-owner --no-privileges "$@"
  else
    echo "无法恢复数据库：未找到 pg_restore，且无可用 postgres 镜像/网络。" >&2
    return 1
  fi
}

# 解析全量文件与后续增量文件
if [ "$MODE" = "--drill" ]; then
  if [ -z "$FULL_FILE" ] || [ "$FULL_FILE" = "latest" ]; then
    FULL_FILE="$(find "$BACKUP_DIR" -maxdepth 1 -type f -name 'patrol_full_*.dump.gz' | sort | tail -n 1)"
  fi
  [ -n "$FULL_FILE" ] && [ -f "$FULL_FILE" ] || { echo "未找到全量备份文件（$BACKUP_DIR）" >&2; exit 1; }
  TS="$(date +%Y%m%d_%H%M%S)"
  TARGET_DB="${TARGET_DB:-patrol_restore_drill_${TS}}"
  CLEANUP_DB=1
elif [ "$MODE" = "--restore" ]; then
  FULL_FILE="${FULL_FILE:-$RESTORE_POS}"
  [ -n "$FULL_FILE" ] && [ -f "$FULL_FILE" ] || { echo "用法: $0 --restore <full.dump.gz> [--target-db patrol]" >&2; exit 1; }
  TARGET_DB="${TARGET_DB:-$DB_NAME}"
  CLEANUP_DB=0
else
  echo "用法: $0 --drill [--backup latest|<full.dump.gz>] | --restore <full.dump.gz> [--target-db patrol]" >&2
  exit 2
fi

FULL_BASE="$(basename "$FULL_FILE")"
FULL_TS="${FULL_BASE#patrol_full_}"; FULL_TS="${FULL_TS%.dump.gz}"
INCR_FILES=()
while IFS= read -r f; do INCR_FILES+=("$f"); done < <(
  find "$(dirname "$FULL_FILE")" -maxdepth 1 -type f -name 'patrol_incr_*.dump.gz' | sort | \
    awk -v base="$FULL_TS" '{n=$0; sub(/.*patrol_incr_/, "", n); sub(/\.dump\.gz$/, "", n); if (n > base) print $0}'
)

if [ "$MODE" = "--drill" ]; then
  psql_cmd postgres -v ON_ERROR_STOP=1 -c "DROP DATABASE IF EXISTS \"$TARGET_DB\" WITH (FORCE);" >/dev/null
  psql_cmd postgres -v ON_ERROR_STOP=1 -c "CREATE DATABASE \"$TARGET_DB\";" >/dev/null
else
  echo "警告：即将覆盖恢复目标库 ${TARGET_DB}，请确认服务已停止。5 秒后继续..." >&2
  sleep 5
fi

pg_restore_pipe "$TARGET_DB" "$FULL_FILE" --clean --if-exists
for f in "${INCR_FILES[@]:-}"; do
  [ -n "$f" ] || continue
  echo "回放增量: $(basename "$f")"
  # 增量备份是 data-only 快照；先清空 public 表再整表回放，避免与全量已有行主键冲突。
  psql_cmd "$TARGET_DB" -v ON_ERROR_STOP=1 -c "SET client_min_messages TO warning; DO \$\$ DECLARE r record; BEGIN FOR r IN (SELECT tablename FROM pg_tables WHERE schemaname = 'public') LOOP EXECUTE format('TRUNCATE TABLE public.%I RESTART IDENTITY CASCADE', r.tablename); END LOOP; END \$\$;" >/dev/null
  pg_restore_pipe "$TARGET_DB" "$f" --data-only
done

TABLE_COUNT="$(psql_cmd "$TARGET_DB" -tAc "SELECT count(*) FROM information_schema.tables WHERE table_schema='public' AND table_name LIKE 'patrol_%';")"
USER_COUNT="$(psql_cmd "$TARGET_DB" -tAc "SELECT count(*) FROM public.patrol_users;" 2>/dev/null || echo 0)"
echo "恢复校验: patrol_* 表=${TABLE_COUNT}，patrol_users 行数=${USER_COUNT}，增量文件数=${#INCR_FILES[@]}"
[ "${TABLE_COUNT:-0}" -gt 0 ] || { echo "恢复校验失败：未发现 patrol_* 表" >&2; exit 1; }

if [ "$CLEANUP_DB" = "1" ]; then
  psql_cmd postgres -v ON_ERROR_STOP=1 -c "DROP DATABASE IF EXISTS \"$TARGET_DB\" WITH (FORCE);" >/dev/null
  echo "恢复演练通过，临时库 ${TARGET_DB} 已清理。"
else
  echo "恢复完成: ${TARGET_DB}"
fi
