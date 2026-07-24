"""认证路由 - Zabbix 登录对接"""

import logging
import uuid

from datetime import datetime, timedelta

import httpx
import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models.models import LoginLog, PatrolUser
from app.schemas.schemas import LoginRequest, LoginResponse, TokenPayload
from app.zabbix.client import ZabbixClient, ZabbixAPIError
logger = logging.getLogger(__name__)

router = APIRouter()
security = HTTPBearer(auto_error=False)

# 服务端会话态：JWT 仅携带 jti，Zabbix 令牌不再下发客户端（修复明文泄露）。
# 进程内普通字典即可（单进程部署）；重启后丢失的会话会由 get_zabbix_client 自动回退恢复。
_SESSION_STORE: dict[str, str] = {}
_SESSION_STORE_MAX = 4096


def _store_session(jti: str, zabbix_token: str) -> None:
    """保存会话态；超过上限时清空最旧一半，避免长期运行内存无限增长。"""
    if len(_SESSION_STORE) >= _SESSION_STORE_MAX:
        for old_jti in list(_SESSION_STORE.keys())[: _SESSION_STORE_MAX // 2]:
            _SESSION_STORE.pop(old_jti, None)
    _SESSION_STORE[jti] = zabbix_token


def create_jwt(username: str, zabbix_token: str, role: str = "viewer") -> str:
    expire = datetime.now() + timedelta(hours=settings.JWT_EXPIRE_HOURS)
    jti = uuid.uuid4().hex
    _store_session(jti, zabbix_token)
    payload = {
        "sub": username,
        "jti": jti,
        "role": role,
        "exp": int(expire.timestamp()),
    }
    return jwt.encode(payload, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)


def decode_token(token: str) -> TokenPayload:
    try:
        payload = jwt.decode(token, settings.JWT_SECRET, algorithms=[settings.JWT_ALGORITHM])
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token 已过期")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="无效的 Token")
    jti = payload.get("jti")
    zabbix_token = _SESSION_STORE.get(jti) if jti else None
    return TokenPayload(
        sub=payload["sub"],
        jti=jti,
        role=payload.get("role", "viewer"),
        exp=payload["exp"],
        zabbix_token=zabbix_token,
    )


async def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(security),
) -> TokenPayload:
    if not credentials:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return decode_token(credentials.credentials)


ROLE_LEVEL = {"viewer": 1, "operator": 2, "admin": 3}


def require_role(min_role: str = "operator"):
    async def checker(user: TokenPayload = Depends(get_current_user)):
        if ROLE_LEVEL.get(user.role, 0) < ROLE_LEVEL.get(min_role, 0):
            raise HTTPException(status_code=403, detail="权限不足")
        return user
    return checker


def get_zabbix_client(user: TokenPayload = Depends(get_current_user)) -> ZabbixClient:
    """解析 Zabbix 凭据并做健康校验；凭据候选顺序为：会话态 > 系统设置 API Token > 用户名/密码。

    每个候选凭据都会用一次轻量 Zabbix 调用做健康校验，失效则自动回退下一个，
    避免"一串坏 api_token 把全部动态路径一锅端"（例如 api_token 填错时已登记的
    username/password 仍应能救场）。保持本函数为 sync def，调用方继续用
    `async with get_zabbix_client(user) as client` / `client = get_zabbix_client(user)`。
    """
    api_url = settings.ZABBIX_API_URL
    timeout = settings.ZABBIX_API_TIMEOUT
    session_token = user.zabbix_token
    db = None
    uname = pwd = apitok = None
    try:
        from app.database import SessionLocal
        from app.models.models import SystemSetting
        db = SessionLocal()
        url_row = db.query(SystemSetting).filter(SystemSetting.key == "zabbix_api_url").first()
        if url_row and url_row.value:
            api_url = url_row.value
        t = db.query(SystemSetting).filter(SystemSetting.key == "zabbix_api_timeout").first()
        if t and t.value:
            timeout = int(t.value)
        uname = db.query(SystemSetting).filter(SystemSetting.key == "zabbix_username").first()
        pwd = db.query(SystemSetting).filter(SystemSetting.key == "zabbix_password").first()
        apitok = db.query(SystemSetting).filter(SystemSetting.key == "zabbix_api_token").first()
    except Exception as e:
        logger.warning("读取 Zabbix 自定义连接配置失败，回退默认值: %s", e, exc_info=True)
    finally:
        if db:
            db.close()

    base = (api_url or "").rstrip("/")
    url = base + "/api_jsonrpc.php" if base else ""

    def _token_valid(tok: str) -> bool:
        """用一次轻量 host.get 校验 Bearer Token 是否有效。

        Zabbix 7.4 对无效/失效 token 的任意方法都返回 error（伪装成 Invalid params），
        因此以 'error' 是否在响应中作为失效判据。
        """
        if not tok or not url:
            return False
        try:
            resp = httpx.post(
                url,
                json={"jsonrpc": "2.0", "method": "host.get",
                      "params": {"output": ["hostid"], "limit": 1}, "id": 1},
                headers={"Content-Type": "application/json-rpc",
                         "Authorization": f"Bearer {tok}"},
                timeout=timeout,
                verify=settings.ZABBIX_VERIFY_SSL,
            )
            return "error" not in resp.json()
        except Exception as e:
            logger.warning("Zabbix 凭据健康校验失败: %s", e)
            return False

    def _login_userpass() -> str | None:
        if not (uname and uname.value and pwd is not None and pwd.value):
            return None
        try:
            resp = httpx.post(
                url,
                json={"jsonrpc": "2.0", "method": "user.login",
                      "params": {"username": uname.value, "password": pwd.value}, "id": 1},
                timeout=timeout,
                verify=settings.ZABBIX_VERIFY_SSL,
            )
            return resp.json().get("result")
        except Exception as e:
            logger.warning("动态登录 Zabbix 失败: %s", e)
            return None

    # 候选顺序：会话态 > 系统设置 API Token > 用户名密码（每个均做健康校验）
    chosen = None
    if session_token and _token_valid(session_token):
        chosen = session_token
    if not chosen and apitok and apitok.value and _token_valid(apitok.value.strip()):
        chosen = apitok.value.strip()
    if not chosen:
        chosen = _login_userpass()
    if not chosen:
        raise HTTPException(
            status_code=401,
            detail="无法获取可用的 Zabbix 凭据（会话态 / API Token / 用户名密码均不可用或已失效），请检查系统设置中的 Zabbix 凭据。",
        )
    client = ZabbixClient(url=api_url, timeout=timeout)
    client._auth_token = chosen
    # 不要在此预建 httpx.AsyncClient：ZabbixClient.__aenter__ 会用正确的
    # verify 配置创建并托管 _client 生命周期，预建会导致该客户端永不关闭（泄漏）。
    return client


@router.post("/login", response_model=LoginResponse)
async def login(req: LoginRequest, request: Request, db: Session = Depends(get_db)):
    """使用 Zabbix 账号登录（记录登录日志）"""
    client_ip = request.client.host if request.client else ""
    user_agent = request.headers.get("user-agent", "")
    login_time = datetime.now()

    try:
        client = ZabbixClient()
        await client.login(req.username, req.password)
    except ZabbixAPIError as e:
        db.add(LoginLog(
            username=req.username, login_time=login_time,
            ip_address=client_ip, user_agent=user_agent,
            status="failed", fail_reason=e.message,
        ))
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Zabbix 认证失败: {e.message}",
        )

    # 角色自举：首个成功登录用户为 admin，其余默认 viewer（最小权限）
    user_row = db.query(PatrolUser).filter(PatrolUser.username == req.username).first()
    if user_row:
        role = user_row.role
    else:
        is_first = db.query(PatrolUser).count() == 0
        role = "admin" if is_first else "viewer"
        db.add(PatrolUser(username=req.username, role=role))
        db.commit()

    jwt_token = create_jwt(req.username, client._auth_token, role)

    db.add(LoginLog(
        username=req.username, login_time=login_time,
        ip_address=client_ip, user_agent=user_agent,
        status="success",
    ))
    db.commit()

    return LoginResponse(access_token=jwt_token, username=req.username, role=role)


@router.post("/verify")
async def verify_token(user: TokenPayload = Depends(get_current_user)):
    return {"valid": True, "username": user.sub}


@router.post("/logout")
async def logout(user: TokenPayload = Depends(get_current_user)):
    if user.jti:
        _SESSION_STORE.pop(user.jti, None)
    return {"message": "已登出"}
