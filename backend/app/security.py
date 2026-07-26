"""本地账号安全工具：密码哈希 / 校验 / 强度校验。

使用标准库 hashlib.scrypt，零新增依赖（避开 passlib/bcrypt 的编译风险）。
哈希串格式：scrypt$<n>$<r>$<p>$<salt_hex>$<key_hex>，自描述参数，便于未来调参。
明文密码绝不入库。
"""

import hashlib
import hmac
import os

# scrypt 参数（CPU/内存代价）：n 必须是 2 的幂
_SCRYPT_N = 2 ** 14
_SCRYPT_R = 8
_SCRYPT_P = 1
_SALT_BYTES = 16
_KEY_LEN = 32

# 存量用户/被禁用账号的不可用占位哈希：verify_password 恒为 False。
DISABLED_HASH = "scrypt$disabled"

# 密码策略
PASSWORD_MIN_LENGTH = 8
VALID_ROLES = ("admin", "operator", "viewer")


def hash_password(password: str) -> str:
    """生成 scrypt 哈希串（含随机 salt 与参数）。"""
    if not password:
        raise ValueError("密码不能为空")
    salt = os.urandom(_SALT_BYTES)
    key = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_KEY_LEN,
    )
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt.hex()}${key.hex()}"


def verify_password(password: str, stored: str) -> bool:
    """恒定时间校验密码；占位/非法哈希一律返回 False。"""
    if not password or not stored:
        return False
    if stored == DISABLED_HASH:
        return False
    try:
        scheme, n_s, r_s, p_s, salt_hex, key_hex = stored.split("$")
        if scheme != "scrypt":
            return False
        n, r, p = int(n_s), int(r_s), int(p_s)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(key_hex)
    except (ValueError, AttributeError):
        return False
    try:
        actual = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=n,
            r=r,
            p=p,
            dklen=len(expected),
        )
    except (ValueError, MemoryError):
        return False
    return hmac.compare_digest(actual, expected)


def validate_password_strength(password: str, username: str = "") -> None:
    """密码强度校验，不合规抛 ValueError（由路由转 422/400）。

    规则（轻量）：长度 ≥ 8；不得与用户名相同。建议含大小写+数字（仅建议，不强制）。
    """
    if not password or len(password) < PASSWORD_MIN_LENGTH:
        raise ValueError(f"密码长度至少 {PASSWORD_MIN_LENGTH} 位")
    if username and password.strip().lower() == username.strip().lower():
        raise ValueError("密码不能与用户名相同")


def validate_role(role: str) -> None:
    """角色枚举校验，非法抛 ValueError。"""
    if role not in VALID_ROLES:
        raise ValueError(f"非法角色：{role}，必须是 {'/'.join(VALID_ROLES)} 之一")
