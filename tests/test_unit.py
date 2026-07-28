# -*- coding: utf-8 -*-
"""
Patrol v1.1.0 灰盒自动化测试 —— L1 单元层 (纯逻辑)
==================================================
直接 import 后端纯函数做单元测试（无网络、无 DB、秒级）：
  - app.security：密码哈希 / 校验 / 禁用哈希 / 强度与角色校验

运行： python3 -m pytest tests/test_unit.py -v
注：本文件仅依赖标准库（hashlib/hmac/os），可在任意装有 python3 的环境运行。
"""
import os
import sys

# 将 backend/ 加入导入路径，以便 `from app.security import ...`
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend")))

from app.security import (  # noqa: E402
    hash_password,
    verify_password,
    DISABLED_HASH,
    validate_password_strength,
    validate_role,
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
    import pytest
    with pytest.raises(ValueError):
        hash_password("")
    assert verify_password("", "scrypt$16384$8$1$00$00") is False
    assert verify_password(PWD, "") is False


def test_disabled_hash_never_verifies():
    # 禁用/占位哈希：任何密码都校验失败（无法登录）
    assert verify_password(PWD, DISABLED_HASH) is False
    assert verify_password("", DISABLED_HASH) is False


def test_password_strength_rules():
    import pytest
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
    import pytest
    for role in ("admin", "operator", "viewer"):
        validate_role(role)  # 不抛异常
    with pytest.raises(ValueError):
        validate_role("superuser")
