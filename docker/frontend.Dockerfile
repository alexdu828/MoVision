# Zabbix 智能巡检系统 - 前端 Dockerfile
# 多阶段构建：Vue 构建阶段 + Nginx 运行阶段

# ── 构建阶段 ──
FROM node:20-alpine AS builder

WORKDIR /app

COPY frontend/package*.json ./
RUN npm config set registry https://registry.npmmirror.com/ \
    && npm install

COPY frontend/ .
# 清理 macOS 打包（tar/scp）可能带入的 AppleDouble 元数据文件（._*），
# 避免其混入构建上下文导致 COPY 异常（与后端 Dockerfile 防御一致）
RUN find /app -name '._*' -delete 2>/dev/null || true
# 允许在构建时通过 --build-arg VITE_API_BASE=http://<backend>:8000 覆盖前端 API 基址（前后端分离部署场景）
ARG VITE_API_BASE
ENV VITE_API_BASE=$VITE_API_BASE
RUN npm config set registry https://registry.npmmirror.com/ \
    && npm run build

# ── 运行阶段 ──
FROM nginx:alpine

# 复制构建产物
COPY --from=builder /app/dist /usr/share/nginx/html

# 复制 Nginx 配置
COPY docker/nginx.conf /etc/nginx/conf.d/default.conf

# 健康检查
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
    CMD wget -qO- http://127.0.0.1:80/api/v1/health || exit 1

EXPOSE 80

CMD ["nginx", "-g", "daemon off;"]
