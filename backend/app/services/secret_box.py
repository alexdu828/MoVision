"""A4/S4：系统敏感配置字段级加密（标准库实现，无新增依赖）。

存储格式：``enc:v1:<base64(nonce || ciphertext || tag)>``。
- 密钥材料由 PATROL_JWT_SECRET 经 HMAC-SHA256 域分离派生（enc_key / mac_key），
  不直接复用 JWT 密钥；
- 随机 128-bit nonce + SHA256-CTR 流加密 + HMAC-SHA256 完整性校验（Encrypt-then-MAC）；
- 读取端对无前缀的历史明文透明兼容；启动迁移会把存量明文加密落库。
"""
import base64
import hashlib
import hmac
import logging
import os

from app.config import settings

logger = logging.getLogger(__name__)

PREFIX = "enc:v1:"
NONCE_LEN = 16
TAG_LEN = 32

# 视为密钥/凭据的 SystemSetting 键（与 routers/settings.py 脱敏集合保持一致）
SENSITIVE_KEYS = {
    "zabbix_password",
    "zabbix_api_token",
    "smtp_password",
    "ai_api_key",
    "wechat_webhook",
    "dingtalk_webhook",
}


def _derive_keys() -> tuple[bytes, bytes]:
    secret = settings.JWT_SECRET.encode("utf-8")
    enc_key = hmac.new(secret, b"patrol-config-enc-v1", hashlib.sha256).digest()
    mac_key = hmac.new(secret, b"patrol-config-mac-v1", hashlib.sha256).digest()
    return enc_key, mac_key


def _keystream(enc_key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        out.extend(hashlib.sha256(enc_key + nonce + counter.to_bytes(4, "big")).digest())
        counter += 1
    return bytes(out[:length])


def is_encrypted(value: str | None) -> bool:
    return isinstance(value, str) and value.startswith(PREFIX)


def encrypt_text(plaintext: str) -> str:
    if plaintext == "":
        return ""
    enc_key, mac_key = _derive_keys()
    nonce = os.urandom(NONCE_LEN)
    raw = plaintext.encode("utf-8")
    stream = _keystream(enc_key, nonce, len(raw))
    cipher = bytes(a ^ b for a, b in zip(raw, stream))
    tag = hmac.new(mac_key, nonce + cipher, hashlib.sha256).digest()
    return PREFIX + base64.urlsafe_b64encode(nonce + cipher + tag).decode("ascii")


def decrypt_text(stored: str) -> str:
    """解密存储值；无前缀视为历史明文直接返回；篡改/密钥不匹配返回空串并记错误。"""
    if not stored:
        return ""
    if not is_encrypted(stored):
        return stored
    try:
        blob = base64.urlsafe_b64decode(stored[len(PREFIX):].encode("ascii"))
        if len(blob) < NONCE_LEN + TAG_LEN:
            raise ValueError("ciphertext too short")
        nonce, cipher, tag = blob[:NONCE_LEN], blob[NONCE_LEN:-TAG_LEN], blob[-TAG_LEN:]
        enc_key, mac_key = _derive_keys()
        expected = hmac.new(mac_key, nonce + cipher, hashlib.sha256).digest()
        if not hmac.compare_digest(tag, expected):
            raise ValueError("tag mismatch")
        stream = _keystream(enc_key, nonce, len(cipher))
        return bytes(a ^ b for a, b in zip(cipher, stream)).decode("utf-8")
    except Exception as e:
        logger.error("敏感配置解密失败（JWT_SECRET 是否变更？）: %s", e)
        return ""


def encrypt_setting(key: str, value: str) -> str:
    """写入 SystemSetting 前调用：仅敏感键加密，非敏感原样返回。"""
    if key not in SENSITIVE_KEYS or value is None:
        return value
    if value == "" or is_encrypted(value):
        return value
    return encrypt_text(str(value))


def decrypt_setting(key: str, value: str | None) -> str:
    """读取 SystemSetting 值时调用：敏感键自动解密，历史明文兼容。"""
    if value is None:
        return ""
    if key not in SENSITIVE_KEYS:
        return value
    return decrypt_text(value)


def encrypt_existing_settings(db) -> int:
    """启动迁移：把存量明文敏感配置原地加密，幂等。返回加密条数。"""
    from app.models.models import SystemSetting
    rows = db.query(SystemSetting).filter(SystemSetting.key.in_(list(SENSITIVE_KEYS))).all()
    changed = 0
    for row in rows:
        if row.value and not is_encrypted(row.value):
            row.value = encrypt_text(row.value)
            changed += 1
    if changed:
        db.commit()
    return changed
