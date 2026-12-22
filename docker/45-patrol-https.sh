#!/bin/sh
# A4：可选 HTTPS 引导。仅当挂载了有效证书 /etc/nginx/certs/fullchain.pem 与 privkey.pem
# 时生成 443 server 并把 80 除健康检查外重定向到 HTTPS；无证书时保持纯 HTTP（兼容现有内网端口）。
set -eu

CERT=/etc/nginx/certs/fullchain.pem
KEY=/etc/nginx/certs/privkey.pem
CONF=/etc/nginx/conf.d/patrol-https.conf

if [ -s "$CERT" ] && [ -s "$KEY" ]; then
  cat > "$CONF" <<'EOF'
# 由 /docker-entrypoint.d/45-patrol-https.sh 在检测到证书时生成
server {
    listen 443 ssl;
    http2 on;
    server_name _;

    ssl_certificate     /etc/nginx/certs/fullchain.pem;
    ssl_certificate_key /etc/nginx/certs/privkey.pem;
    ssl_protocols       TLSv1.2 TLSv1.3;
    ssl_ciphers         HIGH:!aNULL:!MD5;
    ssl_session_cache   shared:SSL:10m;
    ssl_session_timeout 10m;

    add_header Strict-Transport-Security "max-age=31536000" always;
    add_header X-Content-Type-Options nosniff always;
    add_header X-Frame-Options DENY always;

    root /usr/share/nginx/html;
    index index.html;
    gzip on;
    gzip_types text/plain text/css application/json application/javascript text/xml application/xml text/javascript;

    location /api/ {
        proxy_pass http://zabbix-patrol-backend:8000/api/;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto https;
        proxy_read_timeout 120s;
    }
    location = /index.html {
        add_header Strict-Transport-Security "max-age=31536000" always;
        add_header X-Content-Type-Options nosniff always;
        add_header X-Frame-Options DENY always;
        add_header Cache-Control "no-cache" always;
    }
    location / {
        try_files $uri $uri/ /index.html;
    }
}
EOF
  # 80 端口改为仅保留容器健康检查 + 301 跳转到 HTTPS（覆盖默认纯 HTTP 配置，避免同端口重复 server）
  # 对外映射端口可能不是 443（默认 8443），重定向需带上 PATROL_HTTPS_PORT。
  HTTPS_PORT="${PATROL_HTTPS_PORT:-443}"
  if [ "$HTTPS_PORT" = "443" ]; then
    HTTPS_REDIRECT='https://$host$request_uri'
  else
    HTTPS_REDIRECT="https://\$host:${HTTPS_PORT}\$request_uri"
  fi
  cat > /etc/nginx/conf.d/default.conf <<EOF
server {
    listen 80;
    server_name _;
    location = /api/v1/health {
        proxy_pass http://zabbix-patrol-backend:8000/api/v1/health;
    }
    location / {
        return 301 ${HTTPS_REDIRECT};
    }
}
EOF
  echo "[patrol] HTTPS enabled (443)"
else
  rm -f "$CONF"
  echo "[patrol] HTTPS certs not found, HTTP-only mode"
fi
