# Zabbix 智能巡检系统 - 后端 Dockerfile
# 多阶段构建：依赖安装阶段 + 运行阶段

# 全局默认镜像源参数（Docker 中 FROM 之前的 ARG 不会自动进入阶段，
# 必须在每个 FROM 之后用无值的 ARG 重新声明才能使用，见下方）
ARG APT_MIRROR=http://mirrors.aliyun.com/debian
ARG APT_SECURITY_MIRROR=http://mirrors.aliyun.com/debian-security
ARG PYPI_MIRROR=https://mirrors.aliyun.com/pypi/simple/

# ── 构建阶段 ──
FROM python:3.12.8-slim AS builder

# 引入全局 ARG 默认值（必须，否则下方 ${APT_MIRROR} 为空）
ARG APT_MIRROR
ARG APT_SECURITY_MIRROR
ARG PYPI_MIRROR

WORKDIR /app

# 换国内镜像源 + 强制 IPv4（避免容器内 apt 走 IPv6 卡死）
# 兼容传统 /etc/apt/sources.list 与 Debian 12+ 的 deb822 /etc/apt/sources.list.d/*.sources
RUN for f in /etc/apt/sources.list /etc/apt/sources.list.d/*.sources; do \
      [ -e "$f" ] || continue; \
      sed -i "s|http://deb.debian.org/debian|${APT_MIRROR}|g; s|http://deb.debian.org/debian-security|${APT_SECURITY_MIRROR}|g; s|http://security.debian.org/debian-security|${APT_SECURITY_MIRROR}|g" "$f"; \
    done; \
    echo 'Acquire::ForceIPv4 "true";' > /etc/apt/apt.conf.d/99force-ipv4

# 安装系统依赖
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    libpq-dev \
    libcairo2-dev \
    libpango1.0-dev \
    libffi-dev \
    shared-mime-info \
    && rm -rf /var/lib/apt/lists/*

# 安装 Python 依赖（使用阿里云 PyPI 镜像）
COPY requirements.txt .
RUN pip install --no-cache-dir --user -i ${PYPI_MIRROR} -r requirements.txt

# ── 运行阶段 ──
FROM python:3.12.8-slim

ARG APT_MIRROR
ARG APT_SECURITY_MIRROR
ARG PYPI_MIRROR

WORKDIR /app

RUN for f in /etc/apt/sources.list /etc/apt/sources.list.d/*.sources; do \
      [ -e "$f" ] || continue; \
      sed -i "s|http://deb.debian.org/debian|${APT_MIRROR}|g; s|http://deb.debian.org/debian-security|${APT_SECURITY_MIRROR}|g; s|http://security.debian.org/debian-security|${APT_SECURITY_MIRROR}|g" "$f"; \
    done; \
    echo 'Acquire::ForceIPv4 "true";' > /etc/apt/apt.conf.d/99force-ipv4

# 运行时依赖（WeasyPrint 所需的图形库）
# tzdata：时区数据库——python:3.12-slim 默认不含；缺失时 TZ=Asia/Shanghai 被 glibc
# 静默忽略（容器按 UTC 运行，调度/biz_date/报告窗口整体错位 8 小时且无报错）。评审 C2。
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq5 \
    libcairo2 \
    libpango-1.0-0 \
    libpangocairo-1.0-0 \
    fonts-wqy-zenhei \
    shared-mime-info \
    tzdata \
    && rm -rf /var/lib/apt/lists/*

# 非 root 运行用户（weasyprint 所需系统库已装在镜像内，非 root 不影响）
RUN useradd --create-home --uid 1001 appuser && chown appuser:appuser /app

# builder 阶段 pip --user 装到 /root/.local，运行阶段改放 appuser 家目录
COPY --from=builder --chown=appuser:appuser /root/.local /home/appuser/.local
ENV PATH=/home/appuser/.local/bin:$PATH

# 复制应用代码
COPY --chown=appuser:appuser app/ app/
COPY --chown=appuser:appuser alembic.ini ./
COPY --chown=appuser:appuser migrations/ migrations/
COPY --chown=appuser:appuser entrypoint.sh ./
RUN chmod +x entrypoint.sh && mkdir -p /app/artifacts && chown appuser:appuser /app/artifacts

# 清理 macOS 打包（tar/scp）可能带入的 AppleDouble 元数据文件（._*），
# 避免 alembic 加载 ._*0001_*.py 时报 “null bytes” 导致后端容器重启循环
RUN find /app -name '._*' -delete 2>/dev/null || true

USER appuser

# 健康检查
HEALTHCHECK --interval=30s --timeout=10s --retries=3 \
    CMD python3 -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/api/v1/health')" || exit 1

EXPOSE 8000

CMD ["sh", "./entrypoint.sh"]
