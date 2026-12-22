"""鉴权高风险路径单元测试（评审补齐：锁定/pv 失效/角色守卫/过期 token/改密白名单）。

全部走真实 sqlite 会话 + 真实 scrypt/JWT，不 mock 密码学校验；
内存防暴破计数在每个用例前后清理，避免跨用例污染。
"""

import asyncio
import types
from datetime import datetime, timedelta

import jwt as pyjwt
import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.database import Base
from app.models.models import AuditLog, LoginLog, PatrolUser, SystemSetting
from app.routers import auth as m
from app.schemas.auth import LoginRequest
from app.security import hash_password

PWD = "Str0ng#Pass2026"


@pytest.fixture()
def db():
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def _attach(conn, _):
        cur = conn.cursor()
        cur.execute("ATTACH DATABASE ':memory:' AS public")
        cur.close()

    Base.metadata.create_all(engine, tables=[PatrolUser.__table__, LoginLog.__table__, SystemSetting.__table__, AuditLog.__table__])
    s = sessionmaker(bind=engine)()
    yield s
    s.close()


@pytest.fixture(autouse=True)
def _clean_lockouts():
    m.LOGIN_FAIL.clear()
    m.LOGIN_FAIL_IP.clear()
    yield
    m.LOGIN_FAIL.clear()
    m.LOGIN_FAIL_IP.clear()


def _user(db, username="admin", role="admin", pv=0, must_change=False, active=True):
    row = PatrolUser(username=username, password_hash=hash_password(PWD),
                     password_version=pv, must_change_password=must_change,
                     is_active=active, role=role)
    db.add(row)
    db.commit()
    return row


def _request(path="/api/v1/templates", ip="10.0.0.9"):
    return types.SimpleNamespace(
        url=types.SimpleNamespace(path=path),
        client=types.SimpleNamespace(host=ip),
        headers={"user-agent": "pytest"},
    )


def _creds(token):
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)


def _run(coro):
    return asyncio.run(coro)


def _login(db, username="admin", password=PWD, ip="10.0.0.9"):
    return _run(m.login(LoginRequest(username=username, password=password), _request(ip=ip), db))


# ─── 登录防暴破：账号维度 ─────────────────────────────────


def test_account_lockout_after_max_failures(db):
    _user(db)
    for _ in range(m.LOGIN_FAIL_MAX):
        with pytest.raises(HTTPException) as e:
            _login(db, password="wrong-password")
        assert e.value.status_code == 401
    # 第 6 次：即使密码正确也锁定
    with pytest.raises(HTTPException) as e:
        _login(db)
    assert e.value.status_code == 401 and "锁定" in e.value.detail
    assert db.query(LoginLog).filter(LoginLog.fail_reason == "brute_lock").count() == 1


def test_lockout_expires_after_window(db):
    _user(db)
    m.LOGIN_FAIL["admin"] = (m.LOGIN_FAIL_MAX, datetime.now() - timedelta(minutes=m.LOGIN_LOCK_MINUTES + 1))
    resp = _login(db)  # 锁定期已过 → 正常登录
    assert resp.access_token


def test_success_clears_fail_counter(db):
    _user(db)
    for _ in range(m.LOGIN_FAIL_MAX - 1):
        with pytest.raises(HTTPException):
            _login(db, password="wrong-password")
    _login(db)
    assert "admin" not in m.LOGIN_FAIL
    assert "10.0.0.9" not in m.LOGIN_FAIL_IP


# ─── 登录防暴破：IP 维度（批次一修复的回归哨兵）─────────────


def test_user_fail_records_pruned_after_ttl(db):
    """评审 P2#1：超 TTL 的局部失败记录随下次失败写入清理，防字典无界增长；生效中的锁不受影响。"""
    stale = datetime.now() - timedelta(minutes=m.LOGIN_FAIL_TTL_MINUTES + 1)
    m.LOGIN_FAIL["sprayed-user"] = (2, stale)                                    # 未达阈值的陈旧记录
    m.LOGIN_FAIL["admin"] = (m.LOGIN_FAIL_MAX, datetime.now() - timedelta(minutes=1))  # 生效中的锁
    m._record_fail("attacker")
    assert "sprayed-user" not in m.LOGIN_FAIL             # 陈旧局部记录已清理
    assert m.LOGIN_FAIL["admin"][0] == m.LOGIN_FAIL_MAX  # 生效锁保留（5min 锁定 << 60min TTL）
    assert m.LOGIN_FAIL["attacker"][0] == 1              # 本次失败正常计数


def test_ip_lockout_returns_401_not_500(db):
    _user(db)
    m.LOGIN_FAIL_IP["10.0.0.9"] = [datetime.now()] * m.IP_FAIL_MAX
    with pytest.raises(HTTPException) as e:
        _login(db)
    assert e.value.status_code == 401 and "频繁" in e.value.detail
    assert db.query(LoginLog).filter(LoginLog.fail_reason == "ip_locked").count() == 1


def test_ip_window_prunes_old_failures(db):
    _user(db)
    old = datetime.now() - timedelta(minutes=m.IP_WINDOW_MINUTES + 1)
    m.LOGIN_FAIL_IP["10.0.0.9"] = [old] * m.IP_FAIL_MAX
    resp = _login(db)  # 全部超窗 → 不锁定
    assert resp.access_token


def test_unknown_and_wrong_password_share_message(db):
    _user(db)
    with pytest.raises(HTTPException) as e1:
        _login(db, username="no-such-user")
    with pytest.raises(HTTPException) as e2:
        _login(db, password="wrong-password")
    assert e1.value.detail == e2.value.detail  # 不存在与错密同文案，防账号枚举
    # 禁用/需重置账号与不存在/错密同文案（防账号状态枚举；内部原因记 LoginLog.fail_reason）
    _user(db, username="ghost", active=False)
    with pytest.raises(HTTPException) as e3:
        _login(db, username="ghost")
    assert e3.value.status_code == 401 and e3.value.detail == e1.value.detail
    assert db.query(LoginLog).filter(LoginLog.fail_reason == "disabled").count() == 1


# ─── JWT：过期 / 非法 / pv 失效 ───────────────────────────


def test_expired_token_rejected(db):
    _user(db)
    expired = pyjwt.encode(
        {"sub": "admin", "role": "admin", "pv": 0,
         "exp": int((datetime.now() - timedelta(hours=1)).timestamp())},
        settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)
    with pytest.raises(HTTPException) as e:
        _run(m.get_current_user(_request(), _creds(expired), db))
    assert e.value.status_code == 401 and "过期" in e.value.detail


def test_tampered_token_rejected(db):
    _user(db)
    token = m.create_jwt("admin", "admin", 0)
    tampered = token[:-4] + ("AAAA" if not token.endswith("AAAA") else "BBBB")
    with pytest.raises(HTTPException) as e:
        _run(m.get_current_user(_request(), _creds(tampered), db))
    assert e.value.status_code == 401


def test_password_version_mismatch_kicks_session(db):
    _user(db, pv=3)
    stale = m.create_jwt("admin", "admin", pv=2)  # 改密前签发的旧 token
    with pytest.raises(HTTPException) as e:
        _run(m.get_current_user(_request(), _creds(stale), db))
    assert e.value.status_code == 401 and "重新登录" in e.value.detail
    fresh = m.create_jwt("admin", "admin", pv=3)
    payload = _run(m.get_current_user(_request(), _creds(fresh), db))
    assert payload.sub == "admin"


def test_disabled_user_token_rejected(db):
    _user(db, active=False)
    token = m.create_jwt("admin", "admin", 0)
    with pytest.raises(HTTPException) as e:
        _run(m.get_current_user(_request(), _creds(token), db))
    assert e.value.status_code == 401 and "禁用" in e.value.detail


def test_role_authority_from_db_not_token(db):
    _user(db, role="viewer")  # 库已降权
    token = m.create_jwt("admin", "admin", 0)  # token 仍声称 admin
    payload = _run(m.get_current_user(_request(), _creds(token), db))
    assert payload.role == "viewer"


# ─── 强制首登改密白名单 ───────────────────────────────────


def test_must_change_whitelist(db):
    _user(db, must_change=True)
    token = m.create_jwt("admin", "admin", 0)
    for path in ("/api/v1/auth/users/me/password", "/api/v1/auth/verify", "/api/v1/auth/logout"):
        payload = _run(m.get_current_user(_request(path=path), _creds(token), db))
        assert payload.sub == "admin"
    with pytest.raises(HTTPException) as e:
        _run(m.get_current_user(_request(path="/api/v1/settings"), _creds(token), db))
    assert e.value.status_code == 403 and "修改初始密码" in e.value.detail


# ─── require_role 角色守卫 ────────────────────────────────


@pytest.mark.parametrize("role,min_role,allowed", [
    ("viewer", "operator", False),
    ("viewer", "admin", False),
    ("operator", "operator", True),
    ("operator", "admin", False),
    ("admin", "admin", True),
    ("admin", "operator", True),
])
def test_require_role_matrix(role, min_role, allowed):
    checker = m.require_role(min_role)
    payload = m.TokenPayload(sub="u", role=role, pv=0,
                             exp=int((datetime.now() + timedelta(hours=1)).timestamp()))
    if allowed:
        assert _run(checker(user=payload)) is payload
    else:
        with pytest.raises(HTTPException) as e:
            _run(checker(user=payload))
        assert e.value.status_code == 403


def test_missing_credentials_rejected(db):
    with pytest.raises(HTTPException) as e:
        _run(m.get_current_user(_request(), None, db))
    assert e.value.status_code == 401


# ─── Zabbix 凭据校验短缓存 ────────────────────────────────


def test_zabbix_client_token_validation_cached(db, monkeypatch):
    """健康校验结果短 TTL 复用；显式失效后重新校验。"""
    import app.database as database_mod
    from sqlalchemy.orm import sessionmaker

    db.add(SystemSetting(key="zabbix_api_url",
                         value="https://zabbix.example/api_jsonrpc.php"))
    db.add(SystemSetting(key="zabbix_api_token", value="tok-cache-test"))
    db.commit()

    engine = db.get_bind()
    monkeypatch.setattr(database_mod, "SessionLocal",
                        lambda: sessionmaker(bind=engine)())

    posts: list[str] = []
    init_count = 0

    class FakeResp:
        def json(self):
            return {"result": [{"hostid": "1"}]}

    class FakeAsyncClient:
        def __init__(self, *a, **kw):
            nonlocal init_count
            init_count += 1

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, headers=None):
            posts.append(url)
            return FakeResp()

    monkeypatch.setattr(m.httpx, "AsyncClient", FakeAsyncClient)
    m.invalidate_zabbix_client_cache()
    try:
        c1 = _run(m.get_zabbix_client())
        assert c1._auth_token == "tok-cache-test"
        assert len(posts) == 1 and init_count == 1

        c2 = _run(m.get_zabbix_client())
        assert c2._auth_token == "tok-cache-test"
        assert len(posts) == 1 and init_count == 1

        m.invalidate_zabbix_client_cache()
        c3 = _run(m.get_zabbix_client())
        assert c3._auth_token == "tok-cache-test"
        assert len(posts) == 2 and init_count == 2
    finally:
        m.invalidate_zabbix_client_cache()

def test_zabbix_client_retries_transient_disconnect(db, monkeypatch):
    """Zabbix 瞬时断连重试一次即成功，不误报凭据失效。"""
    import app.database as database_mod
    from sqlalchemy.orm import sessionmaker

    db.add(SystemSetting(key="zabbix_api_url",
                         value="https://zabbix.example/api_jsonrpc.php"))
    db.add(SystemSetting(key="zabbix_api_token", value="tok-retry-test"))
    db.commit()

    engine = db.get_bind()
    monkeypatch.setattr(database_mod, "SessionLocal",
                        lambda: sessionmaker(bind=engine)())
    monkeypatch.setattr(m, "ZABBIX_TRANSIENT_RETRY_DELAY_SECONDS", 0)

    calls = 0

    class FakeResp:
        status_code = 200

        def json(self):
            return {"result": [{"hostid": "1"}]}

    class FakeAsyncClient:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, headers=None):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise m.httpx.RemoteProtocolError("Server disconnected without sending a response.")
            return FakeResp()

    monkeypatch.setattr(m.httpx, "AsyncClient", FakeAsyncClient)
    m.invalidate_zabbix_client_cache()
    try:
        client = _run(m.get_zabbix_client())
        assert client._auth_token == "tok-retry-test"
        assert calls == 2
    finally:
        m.invalidate_zabbix_client_cache()


def test_zabbix_client_transient_disconnect_not_reported_as_bad_credentials(db, monkeypatch):
    """持续断连返回 503 并保留网络原因，不能伪装成未配置凭据。"""
    import app.database as database_mod
    from sqlalchemy.orm import sessionmaker

    db.add(SystemSetting(key="zabbix_api_url",
                         value="https://zabbix.example/api_jsonrpc.php"))
    db.add(SystemSetting(key="zabbix_api_token", value="tok-transient-test"))
    db.commit()

    engine = db.get_bind()
    monkeypatch.setattr(database_mod, "SessionLocal",
                        lambda: sessionmaker(bind=engine)())
    monkeypatch.setattr(m, "ZABBIX_TRANSIENT_RETRY_DELAY_SECONDS", 0)

    calls = 0

    class FakeAsyncClient:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, headers=None):
            nonlocal calls
            calls += 1
            raise m.httpx.RemoteProtocolError("")

    monkeypatch.setattr(m.httpx, "AsyncClient", FakeAsyncClient)
    m.invalidate_zabbix_client_cache()
    try:
        with pytest.raises(HTTPException) as exc:
            _run(m.get_zabbix_client())
        assert exc.value.status_code == 503
        assert "暂时不可达" in exc.value.detail
        assert "RemoteProtocolError" in exc.value.detail
        assert calls == 2
    finally:
        m.invalidate_zabbix_client_cache()
