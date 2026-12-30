"""应用配置管理"""

import os
import time
from urllib.parse import quote_plus
from zoneinfo import ZoneInfo

from pydantic import model_validator
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    """应用配置（Pydantic BaseSettings）：PATROL_ 前缀环境变量/.env 覆盖默认值；JWT_SECRET 缺失时启动即失败（fail-fast）。"""

    # 应用基础配置
    APP_NAME: str = "Zabbix 智能巡检系统"
    APP_VERSION: str = "1.11.4"
    DEBUG: bool = False

    # 应用时区（IANA 名称；PATROL_APP_TIMEZONE 可覆盖）——调度与业务日期的唯一来源。
    # 评审 C2：全应用 naive datetime.now()（biz_date/报告窗口/last_run 回写）与 APScheduler
    # CronTrigger 触发时刻都依赖时区，而容器 TZ 环境变量在缺 tzdata 时被 glibc 静默忽略。
    # 故将时区提升为显式契约：构造期 ZoneInfo 校验（fail-fast）+ apply_app_timezone() 对齐
    # 进程本地时间，并显式绑定调度器（scheduler_service._build_scheduler）。
    APP_TIMEZONE: str = "Asia/Shanghai"

    # 数据库配置（默认专用 patrol-postgres，与 Zabbix 数据库隔离）
    DB_HOST: str = "patrol-postgres"
    DB_PORT: int = 5432
    DB_USER: str = "patrol"
    DB_PASSWORD: str = "patrol"
    DB_NAME: str = "patrol"
    # 可选：远程 PostgreSQL 启用 TLS 时设置，如 "require" / "verify-full" / "prefer"
    DB_SSLMODE: str = ""

    @property
    def DATABASE_URL(self) -> str:
        """拼装 SQLAlchemy PostgreSQL 连接串（含可选 sslmode 查询参数）。"""
        url = f"postgresql://{self.DB_USER}:{quote_plus(self.DB_PASSWORD)}@{self.DB_HOST}:{self.DB_PORT}/{self.DB_NAME}"
        if self.DB_SSLMODE:
            url += f"?sslmode={self.DB_SSLMODE}"
        return url

    # Zabbix API 连接配置
    ZABBIX_API_URL: str = "https://zabbix74-web:8443/api_jsonrpc.php"
    # Zabbix 8.0 原生 MCP 地址（留空时由 API 地址推导为同源 /mcp）
    ZABBIX_MCP_URL: str = ""
    ZABBIX_API_TIMEOUT: int = 30
    # M7 安全默认：SSL 校验开启。自签证书场景配置 CA bundle（校验开启时生效，
    # httpx 原生支持证书路径）；容器部署以只读卷挂载证书目录后指向容器内路径。
    ZABBIX_VERIFY_SSL: bool = True
    ZABBIX_CA_BUNDLE: str = ""
    # 网络层瞬时失败重试：总尝试次数与指数退避基数（秒）。覆盖断连/超时/429/5xx；
    # Zabbix 调用均为只读白名单方法，重试幂等安全。
    ZABBIX_RETRY_ATTEMPTS: int = 3
    ZABBIX_RETRY_BACKOFF_SECONDS: float = 0.5

    # JWT 配置（前端会话管理）
    # 安全硬性要求：JWT_SECRET 不再提供任何硬编码默认值，必须由 PATROL_JWT_SECRET
    # 环境变量或 .env 显式配置强随机密钥，否则应用启动时即失败（见 _validate_jwt_secret）。
    JWT_SECRET: str = ""
    JWT_ALGORITHM: str = "HS256"
    JWT_EXPIRE_HOURS: int = 24

    # 初始管理员种子（仅在 patrol_users 为空时生效，首登强制改密）
    ADMIN_USER: str = "admin"
    ADMIN_PASSWORD: str = ""
    # M8：登录页“初始账密提示”公开端点开关（默认关）。
    # /auth/default-credentials 无鉴权公开，暴露管理员明文密码等于全网广播
    # （首登改密前任何人可取走）；仅演示/内网等受控环境显式开启，风险自负。
    EXPOSE_DEFAULT_CREDENTIALS: bool = False

    # CORS 配置（支持逗号分隔或 JSON 数组字符串）
    CORS_ORIGINS: str = "http://localhost:5173,http://localhost:8080"

    @property
    def cors_origins_list(self) -> list[str]:
        """解析 CORS_ORIGINS 为列表"""
        import json
        val = self.CORS_ORIGINS.strip()
        if val.startswith("["):
            try:
                return json.loads(val)
            except json.JSONDecodeError:
                pass
        return [s.strip() for s in val.split(",") if s.strip()]

    # 采集增量最小间隔（秒）：incremental 模式下游标仍新鲜的模板跳过，full 模式忽略
    COLLECTION_INCREMENTAL_INTERVAL_SECONDS: int = 300
    # 巡检任务/结果/趋势等业务数据保留天数
    DATA_RETENTION_DAYS: int = 90
    # 故障历史（巡检故障单 / Zabbix 恢复事件）保留天数
    FAULT_HISTORY_RETENTION_DAYS: int = 180
    # Zabbix 恢复历史同步：首次回溯天数、增量重叠窗口（秒）、调度间隔（分钟）
    ZABBIX_RECOVERY_BACKFILL_DAYS: int = 30
    ZABBIX_RECOVERY_OVERLAP_SECONDS: int = 300
    ZABBIX_RECOVERY_SYNC_MINUTES: int = 5
    # 恢复事件匹配问题事件的最大回看天数
    ZABBIX_RECOVERY_PROBLEM_LOOKBACK_DAYS: int = 180

    # 巡检引擎配置
    INSPECTION_CONCURRENCY: int = 10  # 并发检查数
    INSPECTION_TIMEOUT: int = 60      # 单次检查超时（秒）
    # 数据新鲜度宽限窗口（秒）：监控项末次上报超过 max(2×采集间隔, 该值) 判为数据陈旧→UNKNOWN
    # （评审 C1：防主机失联/监控项停更时 lastvalue 冻结旧值造成假"健康"）
    ITEM_STALE_GRACE_SECONDS: int = 600
    TREND_DAYS: int = 30              # 趋势分析默认回溯天数
    BASELINE_DAYS: int = 7            # 基线构建天数

    # AI 月度 Token 额度（0=不预警）；超过时日志告警并在设置页标记超额
    AI_MONTHLY_TOKEN_BUDGET: int = 0

    # AI Artifact 受控存储：根目录、TTL、单文件大小、用户数量与 XLSX 行数上限
    ARTIFACT_DIR: str = "data/ai-artifacts"
    ARTIFACT_TTL_HOURS: int = 168
    ARTIFACT_MAX_BYTES: int = 2 * 1024 * 1024
    ARTIFACT_MAX_PER_USER: int = 200
    ARTIFACT_MAX_PER_TURN: int = 4
    ARTIFACT_MAX_XLSX_ROWS: int = 5000

    # 评分阈值（A3）：正常 ≥ ok / 告警 ≥ warn / 严重 < warn；环境变量 PATROL_SCORE_* 可配置
    SCORE_OK_THRESHOLD: int = 80
    SCORE_WARN_THRESHOLD: int = 60

    # 通知配置
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_FROM: str = ""
    WECHAT_WEBHOOK: str = ""
    DINGTALK_WEBHOOK: str = ""

    model_config = {"env_prefix": "PATROL_", "env_file": ".env", "extra": "ignore"}

    @model_validator(mode="after")
    def _validate_jwt_secret(self) -> "Settings":
        """JWT_SECRET 必须显式配置为强随机值：缺失/空、仓库公开弱值或过短（<16）一律拒绝启动（fail-fast）。

        仓库与历史示例中出现的公开弱值在此拦截，防止按默认链路部署出可伪造令牌的实例。
        """
        weak_defaults = {
            "zabbix-patrol-secret-key",
            "zabbix-patrol-secret-key-change-in-production",
            "change-me", "changeme", "secret", "please-change-me",
        }
        if not self.JWT_SECRET:
            raise RuntimeError(
                "安全硬性要求：PATROL_JWT_SECRET 未配置，应用拒绝启动。"
                "请用 deploy.sh 生成或手工配置强随机密钥。"
            )
        if self.JWT_SECRET in weak_defaults or len(self.JWT_SECRET) < 16:
            raise RuntimeError(
                "安全硬性要求：PATROL_JWT_SECRET 过弱（公开示例值或长度小于 16）。"
                "请更换为强随机密钥（推荐 openssl rand -hex 32）。"
            )
        return self

    @model_validator(mode="after")
    def _validate_score_thresholds(self) -> "Settings":
        if not (0 < self.SCORE_WARN_THRESHOLD < self.SCORE_OK_THRESHOLD <= 100):
            raise RuntimeError(
                f"配置错误：评分阈值非法 SCORE_OK={self.SCORE_OK_THRESHOLD}, "
                f"SCORE_WARN={self.SCORE_WARN_THRESHOLD}（需 0 < warn < ok <= 100）"
            )
        return self

    @model_validator(mode="after")
    def _validate_app_timezone(self) -> "Settings":
        """APP_TIMEZONE 必须是合法 IANA 时区名，否则拒绝启动（fail-fast，与 JWT_SECRET 同机制）。
        运行时环境缺时区数据（镜像未装 tzdata）时 ZoneInfo 同样在此拦截，避免调度静默漂移。
        """
        try:
            ZoneInfo(self.APP_TIMEZONE)
        except Exception as e:
            raise RuntimeError(
                f"配置错误：PATROL_APP_TIMEZONE={self.APP_TIMEZONE!r} 不是合法 IANA 时区"
                f"（如 Asia/Shanghai）；若时区名合法，则运行环境缺时区数据，请安装 tzdata。原始错误：{e}"
            )
        return self


settings = Settings()


def apply_app_timezone() -> None:
    """将进程本地时区对齐到 settings.APP_TIMEZONE（评审 C2；lifespan 启动时调用一次）。

    全应用 naive datetime.now() 取进程本地时间，而容器 TZ 环境变量缺 tzdata 时被静默忽略
    （回落 UTC）。此处显式写入 TZ 并 tzset() 刷新，使本地时间与 APP_TIMEZONE 恒一致，
    biz_date、报告窗口、last_run_at 遂与调度器触发时区（同一 APP_TIMEZONE）对齐。
    合法性已在 Settings 构造期经 ZoneInfo 验证；Windows 无 tzset 则跳过（部署为 Linux 容器）。
    """
    os.environ["TZ"] = settings.APP_TIMEZONE
    if hasattr(time, "tzset"):
        time.tzset()
