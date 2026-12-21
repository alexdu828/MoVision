"""MCP 服务配置 Schema"""

from pydantic import BaseModel, Field, field_validator, model_validator


class MCPServerIn(BaseModel):
    """新增/更新 MCP 服务入参。headers/env 中敏感值可传 ****** 保留原值。"""
    name: str = Field(..., min_length=1, max_length=100)
    description: str = Field(default="", max_length=500)
    enabled: bool = True
    transport: str = Field(default="stdio", pattern="^(stdio|http|sse)$")
    command: str = Field(default="", max_length=1000)
    args: list[str] = Field(default_factory=list)
    url: str = Field(default="", max_length=2000)
    headers: dict[str, str] = Field(default_factory=dict)
    env: dict[str, str] = Field(default_factory=dict)
    timeout: int = Field(default=30, ge=1, le=300)

    @field_validator("name")
    @classmethod
    def _validate_name(cls, v: str) -> str:
        v = (v or "").strip()
        if not v:
            raise ValueError("服务标识不能为空")
        import re
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}", v):
            raise ValueError("服务标识仅支持字母、数字、下划线和连字符，且以字母或数字开头")
        return v

    @field_validator("command", "url", "description")
    @classmethod
    def _strip_text(cls, v: str) -> str:
        return (v or "").strip()

    @field_validator("args")
    @classmethod
    def _validate_args(cls, v: list[str]) -> list[str]:
        return [str(x) for x in (v or [])]

    @field_validator("headers", "env")
    @classmethod
    def _validate_maps(cls, v: dict[str, str]) -> dict[str, str]:
        out: dict[str, str] = {}
        for key, val in (v or {}).items():
            k = str(key).strip()
            if not k:
                raise ValueError("键名不能为空")
            if len(k) > 200 or len(str(val)) > 8000:
                raise ValueError("键值长度超限")
            out[k] = str(val)
        return out

    @model_validator(mode="after")
    def _validate_transport(self):
        if self.transport == "stdio":
            if not self.command:
                raise ValueError("stdio 模式必须填写启动命令")
        else:
            from urllib.parse import urlparse
            parsed = urlparse(self.url)
            if not self.url or parsed.scheme not in ("http", "https") or not parsed.netloc:
                raise ValueError("HTTP/SSE 模式必须填写合法的 http(s) 服务地址")
        return self


class MCPServerTestIn(MCPServerIn):
    """测试连接入参：携带已保存服务 id 时用库中真实密钥补齐掩码字段。"""
    id: int | None = None
