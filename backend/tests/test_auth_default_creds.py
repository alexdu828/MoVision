"""登录页初始账密提示 + 强制首登改密 单元测试。

覆盖 app/routers/auth.py：
- default_credentials：仅「种子管理员 + 仍持有初始密码（未改密）」时返回账密；
  改密/禁用/无种子密码一律 available=False。
- get_current_user：must_change_password 用户在改密前的请求一律 403，
  白名单（自助改密 / verify / logout）放行。
"""

import asyncio
import types

import pytest
from fastapi import HTTPException

from app.routers import auth as auth_mod
from app.security import hash_password, verify_password

SEED = "InitPass#2026"


class FakeQuery:
    def __init__(self, row):
        self._row = row

    def filter(self, *a, **k):
        return self

    def first(self):
        return self._row


class FakeDB:
    def __init__(self, row):
        self._row = row

    def query(self, *a, **k):
        return FakeQuery(self._row)


def _user(must_change=True, is_active=True, pwd=SEED):
    return types.SimpleNamespace(
        username="admin",
        password_hash=hash_password(pwd) if pwd else "",
        must_change_password=must_change,
        is_active=is_active,
    )


def _run(row, admin_password=SEED, monkeypatch_pwd=SEED):
    """在 patch 掉 settings.ADMIN_PASSWORD 后执行 default_credentials。"""
    original = auth_mod.settings.ADMIN_PASSWORD
    auth_mod.settings.ADMIN_PASSWORD = admin_password
    try:
        return asyncio.run(auth_mod.default_credentials(FakeDB(row)))
    finally:
        auth_mod.settings.ADMIN_PASSWORD = original


def test_returns_creds_when_seed_password_still_active():
    res = _run(_user())
    assert res == {"available": True, "username": "admin", "password": SEED}


def test_hidden_after_password_changed():
    # 改密后 must_change_password=False → 隐藏
    assert _run(_user(must_change=False)) == {"available": False}
    # must_change 仍为 True 但密码已被管理员重置（哈希不再匹配种子密码）→ 隐藏
    assert _run(_user(pwd="SomeoneReset#1")) == {"available": False}


def test_hidden_when_user_disabled_or_no_seed():
    assert _run(_user(is_active=False)) == {"available": False}
    assert _run(None) == {"available": False}          # 用户不存在
    assert _run(_user(), admin_password="") == {"available": False}  # 未配置种子密码


def test_hidden_when_login_lock_present():
    # DISABLED_HASH 占位（禁用账号写入的哈希）不透明文
    row = types.SimpleNamespace(
        username="admin", password_hash=auth_mod.DISABLED_HASH,
        must_change_password=True, is_active=False,
    )
    assert _run(row) == {"available": False}


# ─── get_current_user 强制改密 ─────────────────────────────────────

def _payload():
    return auth_mod.TokenPayload(sub="admin", role="admin", pv=0, exp=9999999999)


def _call_get_current_user(path, must_change):
    row = _user(must_change=must_change)
    row.password_version = 0
    row.role = "admin"
    request = types.SimpleNamespace(url=types.SimpleNamespace(path=path))
    db = FakeDB(row)
    cred = types.SimpleNamespace(credentials="jwt-token")
    original = auth_mod.decode_token
    auth_mod.decode_token = lambda t: _payload()
    try:
        asyncio.run(auth_mod.get_current_user(
            request, cred, db))
        return "pass"
    except HTTPException as e:
        return e.status_code, e.detail
    finally:
        auth_mod.decode_token = original


def test_api_blocked_until_password_changed():
    assert _call_get_current_user("/api/v1/templates", True) == (
        403, "首次登录必须先修改初始密码")


def test_change_password_whitelisted():
    assert _call_get_current_user("/api/v1/auth/users/me/password", True) == "pass"
    assert _call_get_current_user("/api/v1/auth/verify", True) == "pass"
    assert _call_get_current_user("/api/v1/auth/logout", True) == "pass"


def test_normal_user_unaffected():
    assert _call_get_current_user("/api/v1/templates", False) == "pass"


def test_hash_roundtrip_sanity():
    h = hash_password(SEED)
    assert verify_password(SEED, h) and not verify_password("x" + SEED, h)
