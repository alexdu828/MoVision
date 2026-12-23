"""系统设置诊断路由 - Zabbix/SMTP/AI 连接测试"""

import logging

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models.models import SystemSetting
from app.routers.auth import TokenPayload, get_current_user, get_zabbix_client, require_role
from app.routers.settings.core import DEFAULT_SETTINGS

logger = logging.getLogger(__name__)
router = APIRouter()

_WEBHOOK_TEST_HOSTS = {
    "wechat": "qyapi.weixin.qq.com",
    "dingtalk": "oapi.dingtalk.com",
}


def _masked_secret(value: str) -> bool:
    return bool(value) and len(value) >= 3 and set(value) <= set("*•")


@router.post("/test-notify")
async def test_notify_webhook(
    body: dict,
    db: Session = Depends(get_db),
    _r: TokenPayload = Depends(require_role("admin")),
):
    """测试企业微信/钉钉 Webhook（仅 admin；不写发送记录、不改配置）。

    支持传入未保存的 Webhook；空值或脱敏占位符回查已存全局配置。
    """
    import httpx
    from urllib.parse import urlparse

    channel = str(body.get("channel") or "").strip().lower()
    if channel not in _WEBHOOK_TEST_HOSTS:
        return {"success": False, "message": "不支持的推送渠道"}
    webhook = str(body.get("webhook") or "").strip()
    if not webhook or _masked_secret(webhook):
        key = "wechat_webhook" if channel == "wechat" else "dingtalk_webhook"
        row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
        from app.services.secret_box import decrypt_setting
        webhook = decrypt_setting(key, row.value).strip() if row and row.value else ""
    if not webhook:
        return {"success": False, "message": "Webhook 未配置"}

    parsed = urlparse(webhook)
    expected_host = _WEBHOOK_TEST_HOSTS[channel]
    if parsed.scheme != "https" or (parsed.hostname or "").lower() != expected_host:
        return {"success": False, "message": f"Webhook 地址无效：需为 https://{expected_host}/... 开头"}

    title = "巡检平台 Webhook 测试"
    content = "这是一条测试消息，用于验证企业微信/钉钉机器人配置是否可用。"
    if channel == "wechat":
        payload = {"msgtype": "markdown", "markdown": {"content": f"## {title}\n{content}"}}
    else:
        payload = {"msgtype": "markdown", "markdown": {"title": title, "text": f"# {title}\n\n{content}"}}

    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.post(webhook, json=payload)
        if resp.status_code < 200 or resp.status_code >= 300:
            return {"success": False, "message": f"HTTP {resp.status_code}"}
        try:
            result = resp.json()
        except Exception:
            return {"success": False, "message": "响应不是有效 JSON"}
        errcode = result.get("errcode")
        success = result.get("success")
        if (errcode is not None and errcode != 0) or (success is not None and success is False):
            detail = result.get("errmsg") or result.get("message") or ""
            return {"success": False, "message": f"机器人返回失败{('：' + str(detail)) if detail else ''}"}
        return {"success": True, "message": "测试消息发送成功"}
    except httpx.TimeoutException:
        return {"success": False, "message": "请求超时（10s）"}
    except httpx.HTTPError as e:
        return {"success": False, "message": f"网络错误：{type(e).__name__}"}
    except Exception as e:
        logger.error("test webhook err: %s: %s", type(e).__name__, e)
        return {"success": False, "message": f"测试失败：{type(e).__name__}"}


@router.get("/zabbix-info")
async def get_zabbix_info(
    user: TokenPayload = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """获取 Zabbix 系统信息（仅返回真实数据：Zabbix 连通状态 + 数据库版本）"""
    import re
    from sqlalchemy import text

    info = {"server_status": "disconnected", "db_version": "—", "api_version": "—", "host_count": "—"}
    # 数据库版本：直接读取底层 PostgreSQL 真实版本
    try:
        row = db.execute(text("SELECT version()")).fetchone()
        if row:
            m = re.search(r"PostgreSQL\s+[\d.]+", row[0])
            info["db_version"] = m.group(0) if m else row[0].split(" ")[0]
    except Exception as e:
        logger.debug("获取数据库版本失败，保持占位: %s", e, exc_info=True)
    # Zabbix 连通状态：get_zabbix_client 内部已用 host.get 做健康校验，
    # 只要能拿到客户端即说明 Zabbix 已对接且凭据有效 → connected。
    try:
        client = await get_zabbix_client(user)  # 无可用凭据会抛 401
        info["server_status"] = "connected"
        # 版本号：apiinfo.version 为公开方法，不带鉴权裸调最稳（与 test-zabbix 一致）
        try:
            import httpx
            from app.zabbix.client import normalize_api_url
            url = normalize_api_url(client.url)
            if url:
                async with httpx.AsyncClient(timeout=client.timeout, verify=client.verify) as hc:
                    r = await hc.post(
                        url,
                        json={"jsonrpc": "2.0", "method": "apiinfo.version", "params": {}, "id": 1},
                        headers={"Content-Type": "application/json-rpc"},
                    )
                    d = r.json()
                    if "result" in d:
                        info["api_version"] = "Zabbix " + d["result"]
        except Exception as e:
            logger.debug("获取 Zabbix 版本失败，保持占位: %s", e, exc_info=True)
        # 主机数（需鉴权）
        try:
            async with client as c:
                cnt = await c.call("host.get", {"countOutput": True})
                info["host_count"] = str(cnt) + " 台"
        except Exception as e:
            logger.debug("获取主机数失败，保持占位: %s", e, exc_info=True)
    except HTTPException:
        # 无可用 Zabbix 凭据（API Token / 用户名密码均不可用或已失效）
        logger.info("Zabbix 未对接或凭据不可用，server_status=disconnected")
    except Exception as e:
        logger.warning("获取 Zabbix 信息失败，server_status=disconnected: %s", e, exc_info=True)
    return info


@router.post("/test-zabbix")
async def test_zabbix_connection(
    config: dict,
    user: TokenPayload = Depends(get_current_user),
    db: Session = Depends(get_db),
    _r: TokenPayload = Depends(require_role("admin")),
):
    """测试 Zabbix API 连接（仅 admin；可对内网目标发起探测）"""
    # 预初始化：异常处理分支需要引用 url/timeout（异常可能发生在赋值之前）
    url = ""
    timeout = 30
    try:
        api_url = config.get("api_url", ""); api_token = config.get("api_token", "")
        username = config.get("username", ""); password = config.get("password", "")
        # 掩码/空凭据回查库中已存真实值（与 test-ai 同规则）：
        # GET /settings 脱敏为 ******，未重新输入直接测试时不能拿掩码去鉴权
        def _stored(key: str) -> str:
            from app.services.secret_box import decrypt_setting
            row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
            return decrypt_setting(key, row.value) if row and row.value else ""
        if not api_token or (set(api_token) <= set("*•") and len(api_token) >= 3):
            api_token = _stored("zabbix_api_token")
        if not password or (set(password) <= set("*•") and len(password) >= 3):
            password = _stored("zabbix_password")
        if not api_url:
            api_url = _stored("zabbix_api_url") or settings.ZABBIX_API_URL
        if not username:
            username = _stored("zabbix_username")
        # verify_ssl 随表单提交（'true'/'false'）；未传时回查 DB，再回退 env
        _v = config.get("verify_ssl")
        if _v in (None, ""):
            _v = _stored("zabbix_verify_ssl")
        verify = (str(_v).strip().lower() == "true") if _v not in (None, "") else settings.ZABBIX_VERIFY_SSL
        # M7：校验开启且配置了 CA bundle（自签证书）时，httpx 直接支持证书路径
        verify = settings.ZABBIX_CA_BUNDLE if (verify and settings.ZABBIX_CA_BUNDLE) else verify
        # 超时优先取表单显式值（页面可能尚未保存），未传/非法再依次回查 DB/env。
        # 与真实业务客户端（get_zabbix_client）同口径，固定 10s 会在慢链路误报。
        def _timeout_or_none(v):
            try:
                n = int(v)
                return n if n > 0 else None
            except (TypeError, ValueError):
                return None
        raw_timeout = config.get("timeout")
        timeout = _timeout_or_none(raw_timeout) if raw_timeout not in (None, "") else None
        if timeout is None:
            timeout = _timeout_or_none(_stored("zabbix_api_timeout"))
        if timeout is None:
            timeout = _timeout_or_none(settings.ZABBIX_API_TIMEOUT) or 30
        import httpx
        from app.zabbix.client import normalize_api_url
        url = normalize_api_url(api_url)
        if not url: return {"success": False, "message": "API 地址为空"}
        h = {"Content-Type": "application/json-rpc"}
        async with httpx.AsyncClient(timeout=timeout, verify=verify) as client:
            r = await client.post(url, json={"jsonrpc":"2.0","method":"apiinfo.version","params":{},"id":1}, headers=h)
            if r.status_code != 200: return {"success": False, "message": f"HTTP {r.status_code}"}
            d = r.json()
            if "result" not in d: return {"success": False, "message": "非 Zabbix API"}
            ver = d["result"]
            authed = False
            if api_token:
                ah = {**h, "Authorization": f"Bearer {api_token}"}
                r2 = await client.post(url, json={"jsonrpc":"2.0","method":"hostgroup.get","params":{"output":["groupid"],"limit":1},"id":2}, headers=ah)
                if r2.status_code == 200 and "result" in r2.json(): authed = True
            if not authed and username and password:
                r3 = await client.post(url, json={"jsonrpc":"2.0","method":"user.login","params":{"username":username,"password":password},"id":1}, headers=h)
                if r3.status_code == 200 and "result" in r3.json():
                    ah = {**h, "Authorization": f"Bearer {r3.json()['result']}"}
                    r4 = await client.post(url, json={"jsonrpc":"2.0","method":"hostgroup.get","params":{"output":["groupid"],"limit":1},"id":2}, headers=ah)
                    if r4.status_code == 200 and "result" in r4.json(): authed = True
                    # 探测会话用完即注销，避免 Zabbix 侧积累会话；注销失败不影响测试结果
                    try:
                        await client.post(url, json={"jsonrpc":"2.0","method":"user.logout","params":{},"id":3}, headers=ah)
                    except Exception:
                        pass
            if authed: return {"success": True, "message": f"Zabbix {ver} 连接成功", "version": ver}
            return {"success": False, "message": f"认证失败。{ver} 可达但凭据无效", "version": ver}
    except Exception as e:
        logger.error("test zabbix err: %s: %s", type(e).__name__, e)
        # httpx 超时类异常 str() 可能为空，直接透出会让前端显示「未知错误」；
        # 按类型映射为可操作的中文提示，兜底带异常类型名
        detail = str(e).strip()
        try:
            import httpx as _hx
            if isinstance(e, _hx.ConnectTimeout):
                return {"success": False, "message": f"连接超时：{timeout}s 内无法建立到 {url} 的连接（请检查到目标主机的网络/防火墙）"}
            if isinstance(e, _hx.ReadTimeout):
                return {"success": False, "message": f"读取超时：{url} 在 {timeout}s 内未返回，可在系统设置调大「Zabbix 超时」"}
            if isinstance(e, _hx.TimeoutException):
                return {"success": False, "message": f"请求超时（{type(e).__name__}）：{detail or url}"}
            if isinstance(e, _hx.ConnectError):
                cause = (str(e.__cause__).strip() if e.__cause__ else "") or detail
                low = cause.lower()
                if "certificate" in low or "ssl" in low:
                    return {"success": False, "message": f"SSL 证书校验失败：{cause[:100]}（自签名证书请关闭「校验 SSL 证书」）"}
                return {"success": False, "message": f"无法连接 {url}：{cause[:100] or type(e).__name__}"}
        except Exception:
            pass
        name = type(e).__name__
        return {"success": False, "message": f"{name}: {detail[:110]}" if detail else name}


@router.post("/test-smtp")
async def test_smtp(
    config: dict,
    user: TokenPayload = Depends(get_current_user),
    db: Session = Depends(get_db),
    _r: TokenPayload = Depends(require_role("admin")),
):
    """发送测试邮件（仅 admin；SMTP 可被当作外发/探测通道）"""
    try:
        host = config.get("host", "")
        port = int(config.get("port", 587))
        raw_user = config.get("user", "")
        # 与真实发送口径一致：发件人留空时回退登录用户名
        from_addr = config.get("from_addr", "") or raw_user
        login_user = raw_user or from_addr
        password = config.get("password", "")
        to_addr = config.get("to_addr", "")
        # 掩码/空密码回查库中已存真实值（与 test-ai 同规则），否则已保存配置下测试必失败
        if not password or (set(password) <= set("*•") and len(password) >= 3):
            row = db.query(SystemSetting).filter(SystemSetting.key == "smtp_password").first()
            if row and row.value:
                from app.services.secret_box import decrypt_setting
                password = decrypt_setting("smtp_password", row.value)
        # 显式传入的 TLS 模式优先（含旧字段 smtp_tls_mode）；未传时才回查库里已保存配置。
        # 旧实现把"非 off"与"未传"混为一谈，页面切到 required 但未保存测试时会误用库里的 off。
        raw_tls = config.get("tls_mode")
        if raw_tls is None or str(raw_tls).strip() == "":
            raw_tls = config.get("smtp_tls_mode")
        tls_mode = str(raw_tls or "").strip().lower()
        if not tls_mode:
            row = db.query(SystemSetting).filter(SystemSetting.key == "smtp_tls_mode").first()
            tls_mode = (row.value or "").strip().lower() if row and row.value else ""
        tls_off = tls_mode == "off"
        if not host or not from_addr or not to_addr:
            return {"success": False, "message": "SMTP 服务器 / 发件人 / 收件地址 不能为空"}

        # 同步 SMTP 探测移入线程池：慢/黑洞 SMTP 不阻塞事件循环（页面其余请求）
        import asyncio
        from app.services import mailer

        await asyncio.to_thread(
            mailer.deliver_plain, "Zabbix 巡检系统 - 测试邮件",
            "这是一封来自 Zabbix 智能巡检系统的测试邮件。\n\n如果您收到此邮件，说明 SMTP 配置正确。",
            [to_addr], host, port, from_addr, login_user, password, tls_off, timeout=15,
        )
        return {"success": True, "message": "测试邮件已发送"}
    except Exception as e:
        return {"success": False, "message": str(e)[:200]}


@router.post("/test-ai")
async def test_ai_config(
    config: dict,
    user: TokenPayload = Depends(get_current_user),
    db: Session = Depends(get_db),
    _r: TokenPayload = Depends(require_role("admin")),
):
    """测试 AI 模型连接 + 试分析一次（仅 admin；触发上游计费与内网探测）"""
    try:
        api_url = config.get("api_url", "")
        api_key = config.get("api_key", "")
        model = config.get("model", "")
        # 前端加载设置时 API Key 会被后端脱敏为占位符（如 ****** / ●●●●●●），
        # 向导还会把占位符清空；未重新输入就点「测试连接」时须回查库中真实密钥，
        # 否则会用空值/占位符鉴权而必然失败（与 test-zabbix / ai-models 同规则）。
        if not api_key or (set(api_key) <= set("*•") and len(api_key) >= 3):
            row = db.query(SystemSetting).filter(SystemSetting.key == "ai_api_key").first()
            if row and row.value:
                from app.services.secret_box import decrypt_setting
                api_key = decrypt_setting("ai_api_key", row.value)
        if not api_key:
            return {"success": False, "message": "API Key 为空"}
        if not api_url:
            return {"success": False, "message": "API 地址为空"}
        if not model:
            return {"success": False, "message": "模型名称为空"}

        # 解析可选高级参数（带合理默认值，向后兼容旧调用方）
        def _num(val, default, cast):
            try:
                return cast(val) if val not in (None, "") else default
            except (TypeError, ValueError):
                return default

        temperature = _num(config.get("temperature", "0.3"), 0.3, float)
        max_tokens = _num(config.get("max_tokens", "1500"), 1500, int)
        timeout = _num(config.get("timeout", "60"), 60, int)
        prompt_overview = config.get("prompt_overview", "") or DEFAULT_SETTINGS["ai_prompt_overview"]

        from app.services.ai_analyzer import AIAnalyzer
        analyzer = AIAnalyzer(
            api_url=api_url,
            api_key=api_key,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            timeout=timeout,
            prompt_overview=prompt_overview,
        )

        # 1) 连通性校验：经 OpenAICompatibleProvider.chat_completion_message 探针（对齐 provider，非裸 httpx）
        #    混合思考模型（Qwen3/Qwen4、DeepSeek-R1 等）可能把 token 预算全部用于推理链：
        #    content 为空但 reasoning_content 非空——模型存活且在生成，不能误判失败
        #    （message_has_output）；预算 64 保证普通模型也有足够回答空间。
        from app.services.ai.provider import OpenAICompatibleProvider, message_has_output
        provider = OpenAICompatibleProvider(api_url=api_url, api_key=api_key, model=model, timeout=15)
        try:
            probe = await provider.chat_completion_message(
                [{"role": "user", "content": "回复 OK"}],
                max_tokens=64, temperature=0.2,
            )
            if not message_has_output(probe):
                return {"success": False, "message": "模型未返回有效内容（连通性校验失败）"}
        except Exception as e:
            return {"success": False, "message": f"连通性校验失败: {str(e)[:150]}"}

        # 2) 试分析一次：用最小样例数据调一次 analyze，确认模型真能返回内容
        sample_summary = {
            "total_hosts": 1,
            "total_checks": 1,
            "healthy": 0,
            "warning": 1,
            "error": 0,
            "critical": 0,
            "overall_score": 80,
        }
        sample_alerts = [{
            "severity": "warning", "host_name": "web-01",
            "check_name": "CPU 使用率", "current_value": "85", "unit": "%",
        }]
        sample_metrics = [{"host_name": "web-01", "metrics_summary": "CPU 85%, 内存 70%"}]
        try:
            content = await analyzer.analyze(sample_summary, sample_alerts, sample_metrics)
        except Exception as e:
            return {"success": False, "message": f"试分析失败: {str(e)[:200]}"}

        # analyze 内部会吞掉 provider 异常并返回兜底文案，必须经 last_status 判成败，
        # 否则模型真实报错时连接测试会拿兜底 HTML「假成功」
        status = analyzer.last_status()
        if not status.get("ok"):
            return {"success": False, "message": f"试分析失败: {str(status.get('error') or '未知错误')[:200]}"}

        if not content or not content.strip():
            return {"success": False, "message": "模型返回为空，未生成分析内容"}

        return {
            "success": True,
            "message": f"连接成功！模型 {model} 试分析通过，返回 {len(content)} 字符",
        }
    except Exception as e:
        return {"success": False, "message": str(e)[:200]}


@router.post("/ai-models")
async def list_ai_models(
    config: dict,
    user: TokenPayload = Depends(get_current_user),
    db: Session = Depends(get_db),
    _r: TokenPayload = Depends(require_role("admin")),
):
    """探测网关可用模型列表（OpenAI 兼容 GET {base}/models，不计费；仅 admin）。

    掩码/空 Key 回查库中真实值（与 test-zabbix 同规则，兼容向导里已保存 Key 置空场景）；
    网关不支持该端点时返回 success=False，前端降级为手动输入。
    """
    try:
        api_url = config.get("api_url", "")
        api_key = config.get("api_key", "")

        def _stored(key: str) -> str:
            from app.services.secret_box import decrypt_setting
            row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
            return decrypt_setting(key, row.value) if row and row.value else ""

        if not api_key or (set(api_key) <= set("*•") and len(api_key) >= 3):
            api_key = _stored("ai_api_key")
        if not api_url:
            return {"success": False, "message": "API 地址为空"}
        if not api_key:
            return {"success": False, "message": "API Key 为空"}

        from app.services.ai.provider import OpenAICompatibleProvider
        provider = OpenAICompatibleProvider(api_url=api_url, api_key=api_key, model="", timeout=15)
        models = await provider.list_models()
        if not models:
            return {"success": False, "message": "网关返回空模型列表，请手动输入模型名称"}
        return {"success": True, "models": models}
    except Exception as e:
        return {"success": False, "message": f"获取模型列表失败: {str(e)[:150]}"}


@router.get("/ai-status")
async def get_ai_status(user: TokenPayload = Depends(get_current_user)):
    """AI 分析器状态查询（实例级；模块级全局态已移除，实时状态请用「测试连接」接口）"""
    return {
        "ok": None,
        "error": "",
        "elapsed": 0.0,
        "mode": "",
        "at": "",
        "note": "模块级全局态已移除；AI 实时连接状态请使用「测试连接」接口",
    }
