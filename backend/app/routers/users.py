"""用户管理路由（本地账号）。

挂载于 /api/v1/auth 前缀下（与登录同域），因此对外路径为 /api/v1/auth/users*。
管理类写操作一律 require_role("admin")；/users/me/password 为自助改密，仅需登录态。
所有敏感操作写入 AuditLog。
"""

import logging

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.models import PatrolUser, AuditLog
from app.routers.auth import get_current_user, require_role, create_jwt
from app.schemas.schemas import (
    TokenPayload, UserCreate, UserOut, UserRoleUpdate,
    UserResetPassword, UserChangePassword, ChangePasswordResponse,
)
from app.security import hash_password, verify_password, validate_password_strength

logger = logging.getLogger(__name__)

router = APIRouter()


def _audit(db: Session, action: str, operator: str, target: str = "", detail: str = "") -> None:
    db.add(AuditLog(action=action, operator=operator, target=target, detail=detail))


def _active_admin_count(db: Session) -> int:
    return db.query(PatrolUser).filter(
        PatrolUser.role == "admin", PatrolUser.is_active == True  # noqa: E712
    ).count()


def _get_user_or_404(db: Session, username: str) -> PatrolUser:
    row = db.query(PatrolUser).filter(PatrolUser.username == username).first()
    if not row:
        raise HTTPException(status_code=404, detail="用户不存在")
    return row


# ─── 自助改密（放在 {username} 动态路由之前，避免被捕获）──────────────
@router.post("/users/me/password", response_model=ChangePasswordResponse)
async def change_my_password(
    body: UserChangePassword,
    user: TokenPayload = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """用户自助改密：校验旧密码 + 新密码；成功后 pv+1 并返回新 JWT（避免被踢出）。"""
    row = _get_user_or_404(db, user.sub)
    if not verify_password(body.old_password, row.password_hash):
        raise HTTPException(status_code=400, detail="旧密码错误")
    try:
        validate_password_strength(body.new_password, row.username)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    row.password_hash = hash_password(body.new_password)
    row.password_version = (row.password_version or 0) + 1
    row.must_change_password = False
    _audit(db, "password_change", operator=user.sub, target=user.sub)
    db.commit()
    # 用新 pv 重新签发 JWT，客户端更新后续请求
    new_token = create_jwt(row.username, row.role, row.password_version)
    return ChangePasswordResponse(access_token=new_token)


# ─── 管理端（admin only）────────────────────────────────
@router.get("/users", response_model=list[UserOut])
async def list_users(
    _: TokenPayload = Depends(require_role("admin")),
    db: Session = Depends(get_db),
):
    """管理端：按创建时间升序列出全部用户。"""
    rows = db.query(PatrolUser).order_by(PatrolUser.created_at.asc()).all()
    return rows


@router.post("/users", response_model=UserOut)
async def create_user(
    body: UserCreate,
    user: TokenPayload = Depends(require_role("admin")),
    db: Session = Depends(get_db),
):
    """管理端：创建用户（用户名唯一 + 密码强度校验，强制首登改密，写审计）。"""
    if db.query(PatrolUser).filter(PatrolUser.username == body.username).first():
        raise HTTPException(status_code=400, detail="用户名已存在")
    try:
        validate_password_strength(body.password, body.username)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    row = PatrolUser(
        username=body.username,
        password_hash=hash_password(body.password),
        role=body.role,
        password_version=0,
        must_change_password=True,  # 强制首次登录改密
        is_active=True,
    )
    db.add(row)
    _audit(db, "user_create", operator=user.sub, target=body.username, detail=f"role={body.role}")
    db.commit()
    db.refresh(row)
    return row


@router.post("/users/{username}/role", response_model=UserOut)
async def update_role(
    username: str,
    body: UserRoleUpdate,
    user: TokenPayload = Depends(require_role("admin")),
    db: Session = Depends(get_db),
):
    """管理端：修改用户角色（禁止改自己、禁止降级最后一个 admin，写审计）。"""
    if username == user.sub:
        raise HTTPException(status_code=400, detail="不能修改自己的角色")
    row = _get_user_or_404(db, username)
    # 若把最后一个 admin 降级则拒绝
    if row.role == "admin" and body.role != "admin" and _active_admin_count(db) <= 1:
        raise HTTPException(status_code=400, detail="不能降级最后一个管理员")
    old_role = row.role
    row.role = body.role
    _audit(db, "role_change", operator=user.sub, target=username, detail=f"{old_role}->{body.role}")
    db.commit()
    db.refresh(row)
    return row


@router.post("/users/{username}/password", response_model=UserOut)
async def reset_password(
    username: str,
    body: UserResetPassword,
    user: TokenPayload = Depends(require_role("admin")),
    db: Session = Depends(get_db),
):
    """管理员重置密码：无需旧密码；重置后强制改密并使旧会话失效（pv+1）。"""
    row = _get_user_or_404(db, username)
    try:
        validate_password_strength(body.new_password, username)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    row.password_hash = hash_password(body.new_password)
    row.password_version = (row.password_version or 0) + 1
    row.must_change_password = True
    _audit(db, "password_reset", operator=user.sub, target=username)
    db.commit()
    db.refresh(row)
    return row


@router.post("/users/{username}/disable", response_model=UserOut)
async def disable_user(
    username: str,
    user: TokenPayload = Depends(require_role("admin")),
    db: Session = Depends(get_db),
):
    """管理端：禁用用户（禁止禁自己、禁止禁用最后一个 admin）。"""
    if username == user.sub:
        raise HTTPException(status_code=400, detail="不能禁用自己")
    row = _get_user_or_404(db, username)
    if row.role == "admin" and _active_admin_count(db) <= 1:
        raise HTTPException(status_code=400, detail="不能禁用最后一个管理员")
    row.is_active = False
    _audit(db, "user_disable", operator=user.sub, target=username)
    db.commit()
    db.refresh(row)
    return row


@router.post("/users/{username}/enable", response_model=UserOut)
async def enable_user(
    username: str,
    user: TokenPayload = Depends(require_role("admin")),
    db: Session = Depends(get_db),
):
    """管理端：启用用户。"""
    row = _get_user_or_404(db, username)
    row.is_active = True
    _audit(db, "user_enable", operator=user.sub, target=username)
    db.commit()
    db.refresh(row)
    return row


@router.delete("/users/{username}")
async def delete_user(
    username: str,
    user: TokenPayload = Depends(require_role("admin")),
    db: Session = Depends(get_db),
):
    """管理端：删除用户（禁止删自己、禁止删最后一个 admin，写审计）。"""
    if username == user.sub:
        raise HTTPException(status_code=400, detail="不能删除自己")
    row = _get_user_or_404(db, username)
    if row.role == "admin" and _active_admin_count(db) <= 1:
        raise HTTPException(status_code=400, detail="不能删除最后一个管理员")
    db.delete(row)
    _audit(db, "user_delete", operator=user.sub, target=username)
    db.commit()
    return {"message": "已删除"}
