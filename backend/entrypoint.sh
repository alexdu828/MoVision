#!/bin/sh
# zabbix-patrol 后端启动入口：
#   1) 等待数据库 TCP 就绪（避免迁移/启动早于 Postgres）
#   2) 自动执行 Alembic 迁移（alembic upgrade head，幂等，无需手动建表）
#   3) 启动 uvicorn
set -eu

DB_HOST="${PATROL_DB_HOST:-zabbix74-postgres}"
DB_PORT="${PATROL_DB_PORT:-5432}"

echo "[entrypoint] 等待数据库 ${DB_HOST}:${DB_PORT} 就绪..."

wait_for_db() {
  python3 - <<'PY'
import os, socket, sys, time
host = os.getenv("PATROL_DB_HOST", "zabbix74-postgres")
port = int(os.getenv("PATROL_DB_PORT", "5432"))
for _ in range(30):
    try:
        with socket.create_connection((host, port), timeout=3):
            sys.exit(0)
    except OSError:
        pass
    time.sleep(2)
sys.exit(1)
PY
}

if wait_for_db; then
  echo "[entrypoint] 数据库已可达"
else
  echo "[entrypoint] 警告：数据库在超时内未可达，仍尝试继续（迁移可能失败）"
fi

echo "[entrypoint] 执行数据库迁移 (alembic upgrade head)..."
alembic upgrade head

echo "[entrypoint] 启动 uvicorn..."
# --proxy-headers：经 nginx 反代时取 X-Forwarded-For 真实客户端 IP（登录限流/LoginLog 依赖）；
# 后端不映射宿主机端口，仅受信 docker 网络可达，转发头可信
exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips '*'
