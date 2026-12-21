# -*- coding: utf-8 -*-
"""鉴权纯函数单元测试（密码哈希/校验/禁用哈希/强度与角色校验）。"""

import pytest

from app.security import (
    DISABLED_HASH,
    hash_password,
    validate_password_strength,
    validate_role,
    verify_password,
)

PWD = "Secret@123"


def test_hash_is_not_plaintext():
    h = hash_password(PWD)
    assert h != PWD
    assert h.startswith("scrypt$")
    assert "$" in h


def test_verify_roundtrip():
    h = hash_password(PWD)
    assert verify_password(PWD, h) is True
    assert verify_password("wrong-password", h) is False


def test_hash_is_salted():
    h1 = hash_password(PWD)
    h2 = hash_password(PWD)
    # 相同明文 + 随机 salt → 哈希不同
    assert h1 != h2
    # 但都能校验通过
    assert verify_password(PWD, h1) and verify_password(PWD, h2)


def test_empty_inputs_rejected():
    with pytest.raises(ValueError):
        hash_password("")
    assert verify_password("", "scrypt$16384$8$1$00$00") is False
    assert verify_password(PWD, "") is False


def test_disabled_hash_never_verifies():
    # 禁用/占位哈希：任何密码都校验失败（无法登录）
    assert verify_password(PWD, DISABLED_HASH) is False
    assert verify_password("", DISABLED_HASH) is False


def test_password_strength_rules():
    # 长度不足
    with pytest.raises(ValueError):
        validate_password_strength("short")
    # 与用户名相同
    with pytest.raises(ValueError):
        validate_password_strength("admin", username="admin")
    # 合法
    validate_password_strength(PWD)
    validate_password_strength("admin123", username="root")


def test_role_enum():
    for role in ("admin", "operator", "viewer"):
        validate_role(role)  # 不抛异常
    with pytest.raises(ValueError):
        validate_role("superuser")
