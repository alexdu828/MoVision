"""认证与用户管理 Schema"""

from datetime import datetime
from pydantic import BaseModel, Field, field_validator


class LoginRequest(BaseModel):
    """登录请求（巡检系统本地账号）

    长度边界防止超长输入写爆 LoginLog（username 列 100）或在 DB 层触发 DataError。
    """
    username: str = Field(..., min_length=1, max_length=100, description="巡检系统账号")
    password: str = Field(..., min_length=1, max_length=256, description="巡检系统密码")


class LoginResponse(BaseModel):
    """登录响应"""
    access_token: str = Field(..., description="JWT Token")
    token_type: str = "bearer"
    username: str = Field(..., description="用户名")
    role: str = Field(default="viewer", description="角色")
    must_change_password: bool = Field(default=False, description="是否强制修改密码")
    needs_setup: bool = Field(default=False, description="是否需先完成首次配置向导")


class TokenPayload(BaseModel):
    """JWT Token 载荷"""
    sub: str = Field(..., description="用户名")
    jti: str | None = Field(default=None, description="JWT 会话 ID")
    exp: int = Field(..., description="过期时间")
    role: str = Field(default="viewer", description="角色 admin/operator/viewer")
    pv: int = Field(default=0, description="password_version，用于改密即踢校验")


class UserCreate(BaseModel):
    """创建用户（admin）"""
    username: str = Field(..., min_length=1, max_length=100)
    password: str = Field(..., description="初始密码")
    role: str = Field(default="viewer", description="admin/operator/viewer")

    @field_validator("role")
    @classmethod
    def _check_role(cls, v: str) -> str:
        if v not in ("admin", "operator", "viewer"):
            raise ValueError("角色必须是 admin/operator/viewer 之一")
        return v

    @field_validator("password")
    @classmethod
    def _check_password(cls, v: str) -> str:
        if not v or len(v) < 8:
            raise ValueError("密码长度至少 8 位")
        return v


class UserOut(BaseModel):
    """用户输出（绝不含 password_hash）"""
    username: str
    role: str
    is_active: bool = True
    must_change_password: bool = False
    created_at: datetime | None = None
    updated_at: datetime | None = None

    model_config = {"from_attributes": True}


class UserRoleUpdate(BaseModel):
    """修改角色"""
    role: str = Field(..., description="admin/operator/viewer")

    @field_validator("role")
    @classmethod
    def _check_role(cls, v: str) -> str:
        if v not in ("admin", "operator", "viewer"):
            raise ValueError("角色必须是 admin/operator/viewer 之一")
        return v


class UserResetPassword(BaseModel):
    """管理员重置密码（无需旧密码）"""
    new_password: str = Field(..., description="新密码")

    @field_validator("new_password")
    @classmethod
    def _check_password(cls, v: str) -> str:
        if not v or len(v) < 8:
            raise ValueError("密码长度至少 8 位")
        return v


class UserChangePassword(BaseModel):
    """用户自助改密（校验旧密码）"""
    old_password: str = Field(..., description="旧密码")
    new_password: str = Field(..., description="新密码")

    @field_validator("new_password")
    @classmethod
    def _check_password(cls, v: str) -> str:
        if not v or len(v) < 8:
            raise ValueError("密码长度至少 8 位")
        return v


class ChangePasswordResponse(BaseModel):
    """自助改密响应（返回新 JWT，避免旧 token 被踢出）"""
    access_token: str = Field(..., description="新 JWT Token")
    token_type: str = "bearer"
