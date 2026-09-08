"""应用配置管理"""

from urllib.parse import quote_plus

from pydantic import model_validator
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # 应用基础配置
    APP_NAME: str = "Zabbix 智能巡检系统"
    APP_VERSION: str = "1.3.0"
    DEBUG: bool = False

    # 数据库配置（复用 Zabbix PostgreSQL）
    DB_HOST: str = "zabbix74-postgres"
    DB_PORT: int = 5432
    DB_USER: str = "zabbix"
    DB_PASSWORD: str = "zabbix"
    DB_NAME: str = "zabbix"
    # 可选：远程 PostgreSQL 启用 TLS 时设置，如 "require" / "verify-full" / "prefer"
    DB_SSLMODE: str = ""

    @property
    def DATABASE_URL(self) -> str:
        url = f"postgresql://{self.DB_USER}:{quote_plus(self.DB_PASSWORD)}@{self.DB_HOST}:{self.DB_PORT}/{self.DB_NAME}"
        if self.DB_SSLMODE:
            url += f"?sslmode={self.DB_SSLMODE}"
        return url

    # Zabbix API 连接配置
    ZABBIX_API_URL: str = "https://zabbix74-web:8443/api_jsonrpc.php"
    ZABBIX_API_TIMEOUT: int = 30
    ZABBIX_VERIFY_SSL: bool = True

    # JWT 配置（前端会话管理）
    # 安全硬性要求：JWT_SECRET 不再提供任何硬编码默认值，必须由 PATROL_JWT_SECRET
    # 环境变量或 .env 显式配置强随机密钥，否则应用启动时即失败（见 _validate_jwt_secret）。
    JWT_SECRET: str = ""
    JWT_ALGORITHM: str = "HS256"
    JWT_EXPIRE_HOURS: int = 24

    # 初始管理员种子（仅在 patrol_users 为空时生效，首登强制改密）
    ADMIN_USER: str = "admin"
    ADMIN_PASSWORD: str = ""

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

    # 巡检引擎配置
    INSPECTION_CONCURRENCY: int = 10  # 并发检查数
    INSPECTION_TIMEOUT: int = 60      # 单次检查超时（秒）
    TREND_DAYS: int = 30              # 趋势分析默认回溯天数
    BASELINE_DAYS: int = 7            # 基线构建天数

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
        """JWT_SECRET 必须显式配置，缺失或为空时拒绝启动（fail-fast）。"""
        if not self.JWT_SECRET:
            raise RuntimeError(
                "安全硬性要求：PATROL_JWT_SECRET 未配置，应用拒绝启动。"
                "请在 .env 或环境变量中设置强随机密钥。"
            )
        return self


settings = Settings()
