"""通知推送服务 - 企业微信 / 钉钉 / 邮件"""

import asyncio
import logging

import httpx

from app.config import settings

logger = logging.getLogger(__name__)


def _smtp_deliver(subject: str, html_body: str, to_addr: str,
                  host: str, port: int, frm: str, user: str, pw: str,
                  tls_off: bool) -> bool:
    """同步 SMTP 投递（线程池执行，避免阻塞事件循环）。返回是否发送成功。
    投递本体统一委托 services.mailer（四轨共用单一实现）。"""
    from app.services import mailer
    try:
        mailer.deliver_html(subject, html_body,
                            [x.strip() for x in to_addr.split(",") if x.strip()],
                            host, port, frm, user, pw, tls_off, timeout=10)
        return True
    except Exception as e:
        logger.error(f"邮件发送失败: {e}")
        return False


class NotifyService:
    """通知推送服务"""

    async def _db_webhook(self, kind: str, explicit: str = "") -> str:
        """Webhook 优先使用显式目标（计划级），否则读 DB(SystemSetting)，env 兜底。"""
        if explicit and explicit.strip():
            return explicit.strip()
        key = "wechat_webhook" if kind == "wechat" else "dingtalk_webhook"
        env = settings.WECHAT_WEBHOOK if kind == "wechat" else settings.DINGTALK_WEBHOOK
        try:
            from app.database import SessionLocal
            from app.models.models import SystemSetting
            db = SessionLocal()
            try:
                row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
                from app.services.secret_box import decrypt_setting
                val = decrypt_setting(key, row.value) if row and row.value else ""
            finally:
                db.close()
            if val:
                return val
        except Exception as e:
            logger.debug("读取 DB Webhook 失败，回退 env: %s", e)
        return env

    async def send_wechat(self, title: str, content: str, webhook: str = "") -> bool:
        """发送企业微信消息；webhook 为空时回退全局配置。"""
        webhook = await self._db_webhook("wechat", webhook)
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

    async def send_dingtalk(self, title: str, content: str, webhook: str = "") -> bool:
        """发送钉钉消息；webhook 为空时回退全局配置。"""
        webhook = await self._db_webhook("dingtalk", webhook)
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
                from app.services.secret_box import decrypt_setting
                rows = {
                    r.key: decrypt_setting(r.key, r.value)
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
                    results[ch] = await self.send_wechat(
                        title, content, getattr(plan, "wechat_webhook", "") or "")
                elif ch == "dingtalk":
                    results[ch] = await self.send_dingtalk(
                        title, content, getattr(plan, "dingtalk_webhook", "") or "")
            except Exception as e:
                logger.error(f"执行失败提醒渠道 {ch} 异常: {e}")
                results[ch] = False
        return results

    async def send_delivery_failure(self, title: str, content: str,
                                    channels: list[str], email_to: str = "",
                                    wechat_webhook: str = "",
                                    dingtalk_webhook: str = "") -> dict:
        """报告投递失败一行提醒（评审 M3）。

        与执行失败提醒不同，不受 exec_fail_notify 开关约束——"失败须告警不得
        静默"是一票否决条款；email 渠道需 email_to 非空才尝试。返回 {渠道: 是否
        触达}；全部未触达时由调用方 logger.error 兜底。
        """
        results: dict[str, bool] = {}
        for ch in channels:
            try:
                if ch == "email":
                    if not email_to:
                        continue
                    results[ch] = await self.send_mail(
                        title, f"<p>{content.replace(chr(10), '<br>')}</p>", email_to)
                elif ch == "wechat":
                    results[ch] = await self.send_wechat(title, content, wechat_webhook)
                elif ch == "dingtalk":
                    results[ch] = await self.send_dingtalk(title, content, dingtalk_webhook)
            except Exception as e:
                logger.error(f"投递失败提醒渠道 {ch} 异常: {e}")
                results[ch] = False
        return results
