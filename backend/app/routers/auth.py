"""认证路由 - 巡检系统本地账号登录（方向B）。

登录改为校验本地密码哈希，不再依赖 Zabbix 可达；所有 Zabbix 调用统一走系统设置凭据。
JWT 纯无状态（{sub, jti, role, pv, exp}），改密即踢通过 password_version 校验实现。
"""

import asyncio
import logging
import time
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
from app.schemas.auth import LoginRequest, LoginResponse, TokenPayload
from app.security import verify_password, DISABLED_HASH
from app.zabbix.client import ZabbixClient

logger = logging.getLogger(__name__)

router = APIRouter()
security = HTTPBearer(auto_error=False)

# ─── 轻量防暴破：内存失败计数（重启丢失，内部工具可接受）─────────────
LOGIN_FAIL: dict[str, tuple[int, datetime]] = {}     # 按用户名
LOGIN_FAIL_IP: dict[str, list[datetime]] = {}        # 按来源 IP（防匿名循环锁号）
LOGIN_FAIL_MAX = 5
LOGIN_LOCK_MINUTES = 5
IP_FAIL_MAX = 10
IP_WINDOW_MINUTES = 5
LOGIN_FAIL_TTL_MINUTES = 60  # 局部失败记录 TTL 兜底（评审 P2#1），防随机用户名喷洒致字典无界增长

# Zabbix 凭据健康校验短缓存：避免每次列表/详情/状态请求都重复 host.get / user.login。
# 键含 URL、凭据与 SSL 校验配置；配置变更或成功校验失败时不命中。
ZABBIX_CLIENT_CACHE_TTL_SECONDS = 30.0
ZABBIX_TRANSIENT_RETRY_DELAY_SECONDS = float(settings.ZABBIX_RETRY_BACKOFF_SECONDS)
ZABBIX_TRANSIENT_RETRY_ATTEMPTS = max(1, int(settings.ZABBIX_RETRY_ATTEMPTS))
_ZABBIX_CHOSEN_CACHE: dict[tuple, tuple[str, float]] = {}


def _short_exc_text(exc: Exception) -> str:
    """异常摘要：部分 httpx 断连异常 str() 为空，回退异常类名避免日志只剩冒号。"""
    return (str(exc).strip() or type(exc).__name__)[:200]


async def _zabbix_post_with_retry(hc, url: str, payload: dict, headers: dict | None = None):
    """POST Zabbix API；对断连/超时/429/5xx 做有限次指数退避重试。

    返回 (response, transient_error)：解析/凭据失败由调用方依据响应体判定，
    这里只负责网络层与 5xx 的瞬时错误，避免把一次链路抖动误判成凭据失效。
    """
    last_err = None
    attempts = ZABBIX_TRANSIENT_RETRY_ATTEMPTS
    for attempt in range(attempts):
        try:
            resp = await hc.post(url, json=payload, headers=headers)
            status_code = getattr(resp, "status_code", 200)
            if status_code == 429 or 500 <= status_code < 600:
                last_err = f"HTTP {status_code}"
                logger.warning("Zabbix API 返回 %s（第 %s/%s 次）",
                               last_err, attempt + 1, attempts)
            else:
                return resp, None
        except httpx.TransportError as exc:
            last_err = _short_exc_text(exc)
            logger.warning("Zabbix API 连接瞬时失败（第 %s/%s 次）: %s",
                           attempt + 1, attempts, last_err)
        except Exception as exc:
            return None, _short_exc_text(exc)
        if attempt + 1 < attempts:
            await asyncio.sleep(ZABBIX_TRANSIENT_RETRY_DELAY_SECONDS * (2 ** attempt))
    return None, last_err


def _zabbix_json(resp) -> tuple[dict | None, str | None]:
    try:
        data = resp.json()
    except Exception as exc:
        return None, f"响应非 JSON（{_short_exc_text(exc)}）"
    if not isinstance(data, dict):
        return None, "响应格式异常"
    return data, None


def invalidate_zabbix_client_cache() -> None:
    _ZABBIX_CHOSEN_CACHE.clear()


def _is_locked(username: str) -> bool:
    rec = LOGIN_FAIL.get(username)
    if not rec:
        return False
    count, last = rec
    if count >= LOGIN_FAIL_MAX:
        if datetime.now() - last < timedelta(minutes=LOGIN_LOCK_MINUTES):
            return True
        LOGIN_FAIL.pop(username, None)  # 锁定期已过，清零
    return False


def _prune_user_fails(now: datetime) -> None:
    """清理超 TTL 的失败记录（评审 P2#1）。

    _is_locked 只清「已达阈值且锁定期已过」的记录；未达阈值的局部记录
    永远不会被 pop——随机用户名喷洒会让 LOGIN_FAIL 无界增长（内存泄漏面）。
    此处统一 TTL 兜底：超期记录整条移除。最大锁定时长 LOGIN_LOCK_MINUTES
    （5 分钟）远小于 TTL（60 分钟），生效中的锁不受影响；
    代价是同名用户静默 1 小时后累计计数归零（内部工具可接受，IP 维度限流仍生效）。
    """
    expired = [u for u, (_, last) in LOGIN_FAIL.items()
               if now - last > timedelta(minutes=LOGIN_FAIL_TTL_MINUTES)]
    for u in expired:
        LOGIN_FAIL.pop(u, None)


def _record_fail(username: str) -> None:
    now = datetime.now()
    _prune_user_fails(now)
    count = LOGIN_FAIL.get(username, (0, None))[0]
    LOGIN_FAIL[username] = (count + 1, now)


def _clear_fail(username: str) -> None:
    LOGIN_FAIL.pop(username, None)


def _prune_ip_fails(ip: str) -> list[datetime]:
    """清理超窗的 IP 失败记录，返回窗口内剩余记录。"""
    now = datetime.now()
    kept = [t for t in LOGIN_FAIL_IP.get(ip, []) if now - t < timedelta(minutes=IP_WINDOW_MINUTES)]
    LOGIN_FAIL_IP[ip] = kept
    return kept


def _record_ip_fail(ip: str) -> None:
    LOGIN_FAIL_IP.setdefault(ip, []).append(datetime.now())


def _is_ip_locked(ip: str) -> bool:
    """同一来源 IP 在窗口内失败过多即临时拒绝（防匿名批量探测/续锁）。"""
    return len(_prune_ip_fails(ip)) >= IP_FAIL_MAX


# ─── JWT ────────────────────────────────────────────────
def create_jwt(username: str, role: str = "viewer", pv: int = 0) -> str:
    """签发 JWT：载荷含 sub/jti/role/pv/exp，密钥取 settings；返回 JWT 串。"""
    expire = datetime.now() + timedelta(hours=settings.JWT_EXPIRE_HOURS)
    payload = {
        "sub": username,
        "jti": uuid.uuid4().hex,
        "role": role,
        "pv": pv,
        "exp": int(expire.timestamp()),
    }
    return jwt.encode(payload, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)


def decode_token(token: str) -> TokenPayload:
    """解码并校验 JWT 还原 TokenPayload；过期/非法 token 统一抛 401。"""
    try:
        payload = jwt.decode(token, settings.JWT_SECRET, algorithms=[settings.JWT_ALGORITHM])
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token 已过期")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="无效的 Token")
    return TokenPayload(
        sub=payload["sub"],
        jti=payload.get("jti"),
        role=payload.get("role", "viewer"),
        pv=payload.get("pv", 0),
        exp=payload["exp"],
    )


async def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(security),
    db: Session = Depends(get_db),
) -> TokenPayload:
    """FastAPI 依赖：Bearer 令牌 → 校验账号存在/启用/密码版本一致；未完成首登改密时除白名单路径外一律 403；角色以库为准（改角色即时生效）。"""
    if not credentials:
        raise HTTPException(status_code=401, detail="Not authenticated")
    payload = decode_token(credentials.credentials)
    user_row = db.query(PatrolUser).filter(PatrolUser.username == payload.sub).first()
    if not user_row:
        raise HTTPException(status_code=401, detail="账号不存在")
    if not user_row.is_active:
        raise HTTPException(status_code=401, detail="账号已禁用")
    if (user_row.password_version or 0) != payload.pv:
        raise HTTPException(status_code=401, detail="登录已失效，请重新登录")
    # 强制首登改密（服务端兑现）：未改初始密码前，除改密/登出/会话校验外一律 403
    if user_row.must_change_password:
        path = request.url.path
        _allow_until_changed = (
            "/api/v1/auth/users/me/password",  # 自助改密
            "/api/v1/auth/verify",             # 会话恢复探测
            "/api/v1/auth/logout",
        )
        if path not in _allow_until_changed:
            raise HTTPException(status_code=403, detail="首次登录必须先修改初始密码")
    # 授权用数据库 role（权威源），使改角色后立即生效
    payload.role = user_row.role
    return payload


ROLE_LEVEL = {"viewer": 1, "operator": 2, "admin": 3}


def require_role(min_role: str = "operator"):
    """角色守卫依赖工厂：当前用户角色等级低于 min_role 时抛 403。"""
    async def checker(user: TokenPayload = Depends(get_current_user)):
        """守卫内部依赖：注入当前用户并执行角色等级比较。"""
        if ROLE_LEVEL.get(user.role, 0) < ROLE_LEVEL.get(min_role, 0):
            raise HTTPException(status_code=403, detail="权限不足")
        return user
    return checker


async def get_zabbix_client(user=None) -> ZabbixClient:
    """解析 Zabbix 凭据并做健康校验；统一走系统设置凭据（API Token > 用户名/密码）。

    全仓唯一凭据/连接解析入口（调度器复用）：async httpx 校验/登录，
    不再同步阻塞事件循环（慢 Zabbix 时其余请求保持响应）。
    `user` 参数仅为兼容既有调用点保留，内部不使用。
    """
    from app.routers.settings.core import DEFAULT_SETTINGS

    def _val(key: str, row):
        """DB 值优先；未配置时回退 DEFAULT_SETTINGS（与 get_settings 读取口径一致）。"""
        if row is not None and row.value not in (None, ""):
            from app.services.secret_box import decrypt_setting
            return decrypt_setting(key, row.value)
        return DEFAULT_SETTINGS.get(key, "")

    api_url = settings.ZABBIX_API_URL
    timeout = settings.ZABBIX_API_TIMEOUT
    verify = settings.ZABBIX_VERIFY_SSL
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
        v = db.query(SystemSetting).filter(SystemSetting.key == "zabbix_verify_ssl").first()
        if v and v.value not in (None, ""):
            verify = str(v.value).strip().lower() == "true"
        uname = _val("zabbix_username", db.query(SystemSetting).filter(SystemSetting.key == "zabbix_username").first())
        pwd = _val("zabbix_password", db.query(SystemSetting).filter(SystemSetting.key == "zabbix_password").first())
        apitok = _val("zabbix_api_token", db.query(SystemSetting).filter(SystemSetting.key == "zabbix_api_token").first())
    except Exception as e:
        logger.warning("读取 Zabbix 自定义连接配置失败，回退默认值: %s", e, exc_info=True)
    finally:
        if db:
            db.close()

    # 统一走 normalize_api_url：DB/env 存全路径或裸 base 均可，避免二次拼接双后缀
    from app.zabbix.client import normalize_api_url
    url = normalize_api_url(api_url)

    cache_key = (url, (apitok or "").strip(), uname or "", pwd or "", bool(verify))
    cached = _ZABBIX_CHOSEN_CACHE.get(cache_key)
    chosen = None
    if cached is not None:
        if cached[1] > time.monotonic():
            chosen = cached[0]
        else:
            _ZABBIX_CHOSEN_CACHE.pop(cache_key, None)
    transient_error: str | None = None
    if not chosen:
        async with httpx.AsyncClient(timeout=timeout, verify=verify) as hc:
            async def _token_valid(tok: str) -> tuple[bool, str | None]:
                """用一次轻量 host.get 校验 Bearer Token：返回 (有效, 瞬时错误)。"""
                if not tok or not url:
                    return False, None
                resp, err = await _zabbix_post_with_retry(
                    hc,
                    url,
                    {"jsonrpc": "2.0", "method": "host.get",
                     "params": {"output": ["hostid"], "limit": 1}, "id": 1},
                    headers={"Content-Type": "application/json-rpc",
                             "Authorization": f"Bearer {tok}"},
                )
                if err:
                    logger.warning("Zabbix 凭据健康校验失败: %s", err)
                    return False, err
                data, parse_err = _zabbix_json(resp)
                if parse_err:
                    logger.warning("Zabbix 凭据健康校验失败: %s", parse_err)
                    return False, parse_err
                if "error" in data:
                    err_obj = data.get("error") or {}
                    msg = (err_obj.get("data") if isinstance(err_obj, dict) else "") or \
                          (err_obj.get("message") if isinstance(err_obj, dict) else "") or "API Token 无效"
                    logger.warning("Zabbix API Token 校验未通过: %s", str(msg)[:200])
                    return False, None
                if "result" not in data:
                    return False, "响应缺少 result/error"
                return True, None

            async def _login_userpass() -> tuple[str | None, str | None, bool]:
                """用户名密码回退：返回 (token, 瞬时错误, API 是否已应答)。"""
                if not (uname and pwd and url):
                    return None, None, False
                resp, err = await _zabbix_post_with_retry(
                    hc,
                    url,
                    {"jsonrpc": "2.0", "method": "user.login",
                     "params": {"username": uname, "password": pwd}, "id": 1},
                )
                if err:
                    logger.warning("动态登录 Zabbix 失败: %s", err)
                    return None, err, False
                data, parse_err = _zabbix_json(resp)
                if parse_err:
                    logger.warning("动态登录 Zabbix 失败: %s", parse_err)
                    return None, parse_err, False
                if "error" in data:
                    err_obj = data.get("error") or {}
                    msg = (err_obj.get("data") if isinstance(err_obj, dict) else "") or \
                          (err_obj.get("message") if isinstance(err_obj, dict) else "") or "登录失败"
                    logger.warning("用户名密码登录 Zabbix 失败: %s", str(msg)[:200])
                    return None, None, True
                tok = data.get("result")
                return (tok if isinstance(tok, str) and tok else None), None, True

            # 候选顺序：系统设置 API Token > 用户名密码（每个均做健康校验）
            if apitok:
                ok, err = await _token_valid(apitok.strip())
                if ok:
                    chosen = apitok.strip()
                elif err:
                    transient_error = err
            if not chosen:
                chosen, login_err, api_reached = await _login_userpass()
                if login_err and not transient_error:
                    transient_error = login_err
                if api_reached:
                    # 用户名密码请求已被 API 正常应答：网络可达，失败属于凭据问题
                    transient_error = None
        if chosen:
            _ZABBIX_CHOSEN_CACHE[cache_key] = (
                chosen, time.monotonic() + ZABBIX_CLIENT_CACHE_TTL_SECONDS)
            if len(_ZABBIX_CHOSEN_CACHE) > 128:
                now = time.monotonic()
                for key, (_, exp) in list(_ZABBIX_CHOSEN_CACHE.items()):
                    if exp <= now:
                        _ZABBIX_CHOSEN_CACHE.pop(key, None)
    if not chosen:
        if transient_error:
            raise HTTPException(
                status_code=503,
                detail=f"Zabbix API 暂时不可达（{transient_error}），请检查 Zabbix 服务/网络后重试。",
            )
        # 502 而非 401：这是「上游 Zabbix 凭据不可用」，不是本系统会话失效。
        # 401 会被前端拦截器当会话过期清 token 踢回登录页（点巡检报告即退登的根因）。
        raise HTTPException(
            status_code=502,
            detail="无法获取可用的 Zabbix 凭据（系统设置中的 API Token / 用户名密码均不可用或已失效），请在「系统设置」配置 Zabbix 凭据。",
        )
    client = ZabbixClient(url=api_url, timeout=timeout, verify=verify)
    client._auth_token = chosen
    # 不要在此预建 httpx.AsyncClient：ZabbixClient.__aenter__ 会用正确的
    # verify 配置创建并托管 _client 生命周期，预建会导致该客户端永不关闭（泄漏）。
    return client


@router.post("/login", response_model=LoginResponse)
async def login(req: LoginRequest, request: Request, db: Session = Depends(get_db)):
    """使用巡检系统本地账号登录（记录登录日志，含轻量防暴破）"""
    client_ip = request.client.host if request.client else ""
    user_agent = request.headers.get("user-agent", "")[:500]   # LoginLog.user_agent String(500)，超长截断防 DataError 500
    login_time = datetime.now()

    def _fail(reason: str, detail: str, record: bool = True):
        if record:
            _record_fail(req.username)
            if client_ip:
                _record_ip_fail(client_ip)
        db.add(LoginLog(
            username=req.username, login_time=login_time,
            ip_address=client_ip, user_agent=user_agent,
            status="failed", fail_reason=reason,
        ))
        from app.services.audit_service import audit
        audit(db, "login_failed", req.username, req.username, f"reason={reason} ip={client_ip}")
        db.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=detail)

    # IP 维度限流先于账号维度检查：防止攻击者用同一 IP 对多个账号循环试错
    if client_ip and _is_ip_locked(client_ip):
        _fail("ip_locked", "尝试过于频繁，请稍后再试", record=False)

    # 防暴破锁定
    if _is_locked(req.username):
        _fail("brute_lock", "账号已临时锁定，请稍后再试", record=False)

    user_row = db.query(PatrolUser).filter(PatrolUser.username == req.username).first()
    if not user_row:
        _fail("no_user", "账号不存在或密码错误")
    if not user_row.is_active:
        _fail("disabled", "账号不存在或密码错误")   # 与不存在/错密同文案，防账号状态枚举
    if user_row.password_hash == DISABLED_HASH or not user_row.password_hash:
        _fail("need_reset", "账号不存在或密码错误")
    if not verify_password(req.password, user_row.password_hash):
        _fail("bad_password", "账号不存在或密码错误")

    # 登录成功：清除用户/IP 两侧失败计数
    _clear_fail(req.username)
    if client_ip:
        LOGIN_FAIL_IP.pop(client_ip, None)
    db.add(LoginLog(
        username=req.username, login_time=login_time,
        ip_address=client_ip, user_agent=user_agent,
        status="success",
    ))
    from app.services.audit_service import audit
    audit(db, "login_success", req.username, req.username, f"ip={client_ip} role={user_row.role}")
    db.commit()

    jwt_token = create_jwt(user_row.username, user_row.role, user_row.password_version or 0)
    # 首次配置向导：setup_wizard_done 不为 'true' 即视为需先完成向导
    from app.models.models import SystemSetting as _SS
    _wiz = db.query(_SS).filter(_SS.key == "setup_wizard_done").first()
    needs_setup = (_wiz.value if _wiz else "false") != "true"
    return LoginResponse(
        access_token=jwt_token,
        username=user_row.username,
        role=user_row.role,
        must_change_password=bool(user_row.must_change_password),
        needs_setup=needs_setup,
    )


@router.post("/verify")
async def verify_token(user: TokenPayload = Depends(get_current_user)):
    """会话校验端点：token 有效即返回用户名与角色（前端恢复会话用）。"""
    return {"valid": True, "username": user.sub, "role": user.role}


@router.post("/logout")
async def logout(user: TokenPayload = Depends(get_current_user)):
    """无状态 JWT：客户端丢弃 token 即登出（服务端无需清理会话）。"""
    return {"message": "已登出"}


@router.get("/default-credentials")
async def default_credentials(db: Session = Depends(get_db)):
    """登录页初始账密提示（公开接口，默认关闭）。

    M8 安全收紧：本端点无鉴权公开，直接暴露管理员明文密码等于全网广播
    （首登改密前任何人可取走），故由 PATROL_EXPOSE_DEFAULT_CREDENTIALS
    开关控制（默认 false=关，恒返回 available:false，登录页提示条随之隐藏）；
    仅演示/内网等受控环境显式开启。开启后规则同前：
    仅当种子管理员仍持有初始密码（未首登改密）时返回账号密码，
    供登录页展示；一旦改密（must_change_password 置 false 或哈希不再匹配），
    自动不再返回，提示随之消失。管理员重置/禁用账号同样使提示消失。
    """
    empty = {"available": False}
    if not settings.EXPOSE_DEFAULT_CREDENTIALS:
        return empty
    if not settings.ADMIN_PASSWORD:
        return empty
    row = db.query(PatrolUser).filter(
        PatrolUser.username == settings.ADMIN_USER).first()
    if not row or not row.is_active or not row.must_change_password:
        return empty
    if not verify_password(settings.ADMIN_PASSWORD, row.password_hash or ""):
        return empty
    return {
        "available": True,
        "username": settings.ADMIN_USER,
        "password": settings.ADMIN_PASSWORD,
    }
