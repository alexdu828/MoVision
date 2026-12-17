#!/usr/bin/env bash
# A5：巡检数据库备份脚本（pg_dump 自定义格式 + 保留 ≥30 天）
#
# 用法：
#   ./scripts/backup_db.sh                 # 读 .env / 环境变量
#   BACKUP_DIR=/opt/patrol-backups ./scripts/backup_db.sh
#
# 环境变量（均可用 .env）：
#   PATROL_DB_HOST / PATROL_DB_PORT / PATROL_DB_USER / PATROL_DB_PASSWORD / PATROL_DB_NAME
#   BACKUP_DIR（默认 /opt/patrol-backups）  BACKUP_RETENTION_DAYS（默认 30）
#   PATROL_PG_CONTAINER（默认 zabbix74-postgres，容器存在时优先走 docker exec）
#
# 恢复示例（先停服务并确认目标库）：
#   gunzip -c /opt/patrol-backups/patrol_2026-01-01_02-00-00.dump.gz \
#     | docker exec -i zabbix74-postgres pg_restore -U zabbix -d zabbix --clean --if-exists --no-owner
# 建议每季度做一次恢复到临时库的演练（校验表数量与 patrol_users 行数）。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [ -f "$ROOT/.env" ]; then
  # shellcheck disable=SC1090
  set -a; . "$ROOT/.env"; set +a
fi

DB_HOST="${PATROL_DB_HOST:-zabbix74-postgres}"
DB_PORT="${PATROL_DB_PORT:-5432}"
DB_USER="${PATROL_DB_USER:-zabbix}"
DB_PASS="${PATROL_DB_PASSWORD:-${POSTGRES_PASSWORD:-zabbix}}"
DB_NAME="${PATROL_DB_NAME:-zabbix}"
BACKUP_DIR="${BACKUP_DIR:-/opt/patrol-backups}"
KEEP_DAYS="${BACKUP_RETENTION_DAYS:-30}"
PG_CONTAINER="${PATROL_PG_CONTAINER:-zabbix74-postgres}"

mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"
TS="$(date +%Y-%m-%d_%H-%M-%S)"
OUT="$BACKUP_DIR/patrol_${TS}.dump.gz"
TMP="${OUT}.part"
trap 'rm -f "$TMP"' EXIT

if command -v docker >/dev/null 2>&1 && docker ps --format '{{.Names}}' | grep -qx "$PG_CONTAINER"; then
  docker exec -e PGPASSWORD="$DB_PASS" "$PG_CONTAINER" \
    pg_dump -U "$DB_USER" -d "$DB_NAME" -Fc --no-owner --no-privileges \
    | gzip -9 > "$TMP"
else
  export PGPASSWORD="$DB_PASS"
  pg_dump -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" \
    -Fc --no-owner --no-privileges | gzip -9 > "$TMP"
fi

# 完整性最小校验：非空且 gzip/归档头可读
[ -s "$TMP" ] || { echo "备份为空：$OUT" >&2; exit 1; }
gzip -t "$TMP"
mv "$TMP" "$OUT"

# 保留策略：至少 30 天（即使数量很多也不在保留期内删除）
find "$BACKUP_DIR" -maxdepth 1 -type f -name 'patrol_*.dump.gz' \
  -mtime +"$KEEP_DAYS" -delete
echo "备份完成: $OUT ($(du -h "$OUT" | cut -f1))，保留最近 ${KEEP_DAYS} 天内备份"
