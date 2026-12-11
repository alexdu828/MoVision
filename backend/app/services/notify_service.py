"""通知推送服务 - 企业微信 / 钉钉 / 邮件"""

import asyncio
import logging

import httpx

from app.config import settings

logger = logging.getLogger(__name__)


def _smtp_deliver(subject: str, html_body: str, to_addr: str,
                  host: str, port: int, frm: str, user: str, pw: str,
                  tls_off: bool) -> bool:
    """同步 SMTP 投递（线程池执行，避免阻塞事件循环）。返回是否发送成功。"""
    import smtplib
    from email.mime.text import MIMEText
    from email.mime.multipart import MIMEMultipart

    try:
        # 内联 CSS：163/Gmail 等 Webmail 会删 <style> 标签，需提前转为 inline style
        try:
            import premailer
            import cssutils
            cssutils.log.setLevel(cssutils.log.CRITICAL)
            html_body = premailer.transform(html_body)
        except Exception as e:
            logger.debug("CSS 内联失败（降级发送原始 HTML）: %s", e)

        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = frm
        msg["To"] = to_addr
        msg.attach(MIMEText(html_body, "html", "utf-8"))

        import ssl
        ctx = ssl.create_default_context()   # 校验证书链+主机名（默认不校验会泄 SMTP 凭据给 MITM）
        if port == 465:
            server = smtplib.SMTP_SSL(host, port, timeout=10, context=ctx)
        else:
            server = smtplib.SMTP(host, port, timeout=10)
            if not tls_off:  # v1.9.1：smtp_tls_mode=off 允许内网明文网关
                server.starttls(context=ctx)
        try:
            if user and pw:
                server.login(user, pw)
            # strip 收件人（"a@x, b@y" 带空格会被服务器拒收）；部分拒收视为失败
            refused = server.sendmail(frm, [x.strip() for x in to_addr.split(",") if x.strip()], msg.as_string())
            if refused:
                logger.error("部分收件人被拒收: %s", list(refused))
                return False
        finally:
            server.quit()
        return True
    except Exception as e:
        logger.error(f"邮件发送失败: {e}")
        return False


class NotifyService:
    """通知推送服务"""

    async def _db_webhook(self, kind: str) -> str:
        """Webhook 优先读 DB(SystemSetting)，env 兜底。"""
        key = "wechat_webhook" if kind == "wechat" else "dingtalk_webhook"
        env = settings.WECHAT_WEBHOOK if kind == "wechat" else settings.DINGTALK_WEBHOOK
        try:
            from app.database import SessionLocal
            from app.models.models import SystemSetting
            db = SessionLocal()
            try:
                row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
                val = row.value if row and row.value else ""
            finally:
                db.close()
            if val:
                return val
        except Exception as e:
            logger.debug("读取 DB Webhook 失败，回退 env: %s", e)
        return env

    async def send_wechat(self, title: str, content: str) -> bool:
        """发送企业微信消息"""
        webhook = await self._db_webhook("wechat")
        if not webhook:
            logger.warning("企业微信 Webhook 未配置")
            return False

        payload = {
            "msgtype": "markdown",
            "markdown": {
                "content": f"## {title}\n{content}",
            },
        }
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.post(webhook, json=payload)
                resp.raise_for_status()
                result = resp.json()
                if result.get("errcode") != 0:
                    logger.error(f"企业微信推送失败: {result}")
                    return False
                return True
        except Exception as e:
            logger.error(f"企业微信推送异常: {e}")
            return False

    async def send_dingtalk(self, title: str, content: str) -> bool:
        """发送钉钉消息"""
        webhook = await self._db_webhook("dingtalk")
        if not webhook:
            logger.warning("钉钉 Webhook 未配置")
            return False

        payload = {
            "msgtype": "markdown",
            "markdown": {
                "title": title,
                "text": f"# {title}\n\n{content}",
            },
        }
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.post(webhook, json=payload)
                resp.raise_for_status()
                result = resp.json()
                errcode = result.get("errcode")
                success = result.get("success")
                # 钉钉旧版自定义机器人: {errcode:0}；连接平台/企业内部机器人: {success:true}
                # 两者任一表示成功；显式 errcode!=0 或 success==false 才判失败
                if (errcode is not None and errcode != 0) or (success is not None and success is False):
                    logger.error(f"钉钉推送失败: {result}")
                    return False
                return True
        except Exception as e:
            logger.error(f"钉钉推送异常: {e}")
            return False

    async def send_mail(self, subject: str, html_body: str, to_addr: str) -> bool:
        """发送邮件：SMTP 配置优先读 DB(SystemSetting 单一配置源)，env 兜底。
        投递本体在 _smtp_deliver（asyncio.to_thread），避免同步 SMTP 阻塞事件循环。"""

        if not to_addr:
            logger.warning("邮件收件人为空，跳过")
            return False

        host = port = frm = user = pw = ""
        rows: dict = {}
        try:
            from app.database import SessionLocal
            from app.models.models import SystemSetting
            db = SessionLocal()
            try:
                rows = {
                    r.key: r.value
                    for r in db.query(SystemSetting).filter(
                        SystemSetting.key.in_(
                            ["smtp_host", "smtp_port", "smtp_from", "smtp_user", "smtp_password",
                             "smtp_tls_mode"]
                        )
                    ).all()
                }
            finally:
                db.close()
            host = rows.get("smtp_host", "") or ""
            port = int(rows.get("smtp_port", "") or 0) or 0
            frm = rows.get("smtp_from", "") or ""
            user = rows.get("smtp_user", "") or frm
            pw = rows.get("smtp_password", "") or ""
        except Exception as e:
            logger.debug("读取 DB SMTP 配置失败，回退 env: %s", e)

        host = host or settings.SMTP_HOST
        port = port or settings.SMTP_PORT or 587   # 默认端口与 digest/plan 轨一致
        frm = frm or settings.SMTP_FROM
        user = user or settings.SMTP_USER
        pw = pw or settings.SMTP_PASSWORD
        port = int(port)

        if not host or not frm:
            logger.warning("SMTP 未配置（DB / env 均无），跳过邮件发送")
            return False

        try:
            return await asyncio.to_thread(
                _smtp_deliver, subject, html_body, to_addr,
                host, port, frm, user, pw,
                (rows.get("smtp_tls_mode") or "").strip().lower() == "off",
            )
        except Exception as e:
            logger.error(f"邮件发送失败: {e}")
            return False

    async def send_exec_failure(self, plan, job_name: str, error: str) -> dict:
        """巡检执行失败一行提醒（v1.5.0 起唯一的执行期通知）。

        走所属汇总分析计划的渠道/收件人配置；无计划或无渠道则静默。
        完整报告不在执行期发送（由计划发送时刻统一出报）。
        """
        from datetime import datetime
        channels = [c.strip() for c in (plan.notify_method or "").split(",") if c.strip()]
        if not channels:
            return {}
        title = f"⛔ 巡检执行失败: {job_name}"
        brief = (error or "")[:200]
        content = (f"> **计划**: {plan.name}\n\n> **任务**: {job_name}\n\n"
                   f"> **时间**: {datetime.now():%Y-%m-%d %H:%M}\n\n> **错误**: {brief}")
        results: dict[str, bool] = {}
        for ch in channels:
            try:
                if ch == "email":
                    results[ch] = await self.send_mail(
                        title, f"<p>{content.replace(chr(10), '<br>')}</p>", plan.notify_target or "")
                elif ch == "wechat":
                    results[ch] = await self.send_wechat(title, content)
                elif ch == "dingtalk":
                    results[ch] = await self.send_dingtalk(title, content)
            except Exception as e:
                logger.error(f"执行失败提醒渠道 {ch} 异常: {e}")
                results[ch] = False
        return results
