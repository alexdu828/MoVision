"""通知推送服务 - 企业微信 / 钉钉 / 邮件"""

import logging

import httpx

from app.config import settings

logger = logging.getLogger(__name__)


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
        """发送邮件：SMTP 配置优先读 DB(SystemSetting 单一配置源)，env 兜底。"""
        import smtplib
        from email.mime.text import MIMEText
        from email.mime.multipart import MIMEMultipart

        if not to_addr:
            logger.warning("邮件收件人为空，跳过")
            return False

        host = port = frm = user = pw = ""
        try:
            from app.database import SessionLocal
            from app.models.models import SystemSetting
            db = SessionLocal()
            try:
                rows = {
                    r.key: r.value
                    for r in db.query(SystemSetting).filter(
                        SystemSetting.key.in_(
                            ["smtp_host", "smtp_port", "smtp_from", "smtp_user", "smtp_password"]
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
        port = port or settings.SMTP_PORT or 465
        frm = frm or settings.SMTP_FROM
        user = user or settings.SMTP_USER
        pw = pw or settings.SMTP_PASSWORD
        port = int(port)

        if not host or not frm:
            logger.warning("SMTP 未配置（DB / env 均无），跳过邮件发送")
            return False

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

            if port == 465:
                server = smtplib.SMTP_SSL(host, port, timeout=10)
            else:
                server = smtplib.SMTP(host, port, timeout=10)
                server.starttls()
            if user and pw:
                server.login(user, pw)
            server.sendmail(frm, to_addr.split(","), msg.as_string())
            server.quit()
            return True
        except Exception as e:
            logger.error(f"邮件发送失败: {e}")
            return False

    async def send_inspection_report_email(self, task, to_addr: str) -> bool:
        """发送单次巡检报告邮件：HTML 正文 + PDF 附件（与企业微信/钉钉的摘要不同，邮件发完整报告）。

        邮件正文为 ReportService.generate_html 生成的完整报告；weasyprint 可用时附 PDF，
        失败则仅发 HTML（降级）。SMTP 配置读取同 send_mail。
        """
        if not to_addr:
            logger.warning("邮件收件人为空，跳过报告发送")
            return False

        # 读取 SMTP 配置（DB 优先，env 兜底）
        host = port = frm = user = pw = ""
        try:
            from app.database import SessionLocal
            from app.models.models import SystemSetting
            db = SessionLocal()
            try:
                rows = {
                    r.key: r.value
                    for r in db.query(SystemSetting).filter(
                        SystemSetting.key.in_(
                            ["smtp_host", "smtp_port", "smtp_from", "smtp_user", "smtp_password"]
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
        port = port or settings.SMTP_PORT or 465
        frm = frm or settings.SMTP_FROM
        user = user or settings.SMTP_USER
        pw = pw or settings.SMTP_PASSWORD
        port = int(port)
        if not host or not frm:
            logger.warning("SMTP 未配置（DB / env 均无），跳过报告邮件")
            return False

        # 取巡检结果并生成完整 HTML 报告（重新取 task，避免跨 session detached 实例）
        try:
            from app.database import SessionLocal
            from app.models.models import InspectionResult, InspectionTask
            from app.services.report_service import ReportService
            task_id = getattr(task, "id", None)
            db = SessionLocal()
            try:
                task = db.query(InspectionTask).filter(InspectionTask.id == task_id).first()
                if not task:
                    logger.error("巡检任务不存在，无法生成报告: task_id=%s", task_id)
                    return False
                results = db.query(InspectionResult).filter(
                    InspectionResult.task_id == task_id
                ).all()
                # 拉取当前 Zabbix 告警，与查看/导出报告口径统一（D2）；无会话态走系统设置凭据
                from app.routers.reports import _build_zabbix_alerts
                zabbix_alerts = await _build_zabbix_alerts(results)
                html = ReportService().generate_html(task, results, zabbix_alerts)
            finally:
                db.close()
        except Exception as e:
            logger.error("生成巡检报告 HTML 失败: %s", e)
            return False

        import smtplib
        from email.mime.multipart import MIMEMultipart
        from email.mime.text import MIMEText
        from email.mime.application import MIMEApplication

        # 内联 CSS：163/Gmail 等 Webmail 会删 <style> 标签，需提前转为 inline style
        try:
            import premailer
            import cssutils
            cssutils.log.setLevel(cssutils.log.CRITICAL)
            html = premailer.transform(html)
        except Exception as e:
            logger.debug("CSS 内联失败（降级发送原始 HTML）: %s", e)

        subject = f"🔍 巡检报告: {getattr(task, 'template_name', '')}"
        msg = MIMEMultipart()
        msg["Subject"] = subject
        msg["From"] = frm
        msg["To"] = to_addr
        msg.attach(MIMEText(html, "html", "utf-8"))
        # 附 PDF（失败降级仅 HTML）
        try:
            from weasyprint import HTML as WHTML
            pdf = WHTML(string=html).write_pdf()
            a = MIMEApplication(pdf, _subtype="pdf")
            a.add_header(
                "Content-Disposition", "attachment",
                filename=f"inspection_report_{getattr(task, 'id', 'task')}.pdf",
            )
            msg.attach(a)
        except Exception as e:
            logger.warning("报告 PDF 生成失败，仅发送 HTML: %s", e)

        try:
            if port == 465:
                server = smtplib.SMTP_SSL(host, port, timeout=15)
            else:
                server = smtplib.SMTP(host, port, timeout=15)
                server.starttls()
            if user and pw:
                server.login(user, pw)
            server.sendmail(frm, to_addr.split(","), msg.as_string())
            server.quit()
            return True
        except Exception as e:
            logger.error(f"报告邮件发送失败: {e}")
            return False

    async def dispatch_notify(self, schedule_job, task, email_target: str | None = None) -> dict:
        """按 schedule_job.notify_method（逗号分隔多渠道）分发巡检结果通知。

        返回 {channel: bool}；未配置渠道静默跳过并记 warning；
        单渠道异常不阻断其他渠道发送。
        """
        method = (getattr(schedule_job, "notify_method", "") or "").strip()
        if not method:
            return {}
        channels = [m.strip() for m in method.split(",") if m.strip()]
        title = f"🔍 巡检报告: {getattr(task, 'template_name', '')}"
        score = getattr(task, "overall_score", None)
        content = (
            f"> **计划**: {getattr(schedule_job, 'name', '')}\n\n"
            f"> **模板**: {getattr(task, 'template_name', '')}\n\n"
            f"> **评分**: {score if score is not None else '—'}/100\n\n"
            f"> **主机数**: {getattr(task, 'total_hosts', 0)} | "
            f"**巡检指标**: {getattr(task, 'total_checks', 0)}\n\n"
            f"> ✅ 健康: {getattr(task, 'healthy_count', 0)} | "
            f"⚠️ 告警: {getattr(task, 'warning_count', 0)} | "
            f"❌ 错误: {getattr(task, 'error_count', 0)} | "
            f"🔴 严重: {getattr(task, 'critical_count', 0)}\n\n"
            f"> **时间**: {getattr(task, 'finished_at', '')}\n"
        )
        target = (email_target or getattr(schedule_job, "notify_target", "") or "").strip()
        results: dict[str, bool] = {}
        for ch in channels:
            try:
                if ch == "email":
                    if not target:
                        logger.warning("邮件通知缺少收件人，跳过: %s", getattr(schedule_job, "name", ""))
                        results[ch] = False
                        continue
                    # 邮件发完整 HTML 报告 + PDF 附件（企业微信/钉钉走下方摘要）
                    results[ch] = await self.send_inspection_report_email(task, target)
                elif ch == "wechat":
                    results[ch] = await self.send_wechat(title, content)
                elif ch == "dingtalk":
                    results[ch] = await self.send_dingtalk(title, content)
                else:
                    logger.warning("未知通知渠道，跳过: %s", ch)
                    results[ch] = False
            except Exception as e:
                logger.error("通知渠道 %s 发送异常: %s", ch, e)
                results[ch] = False
        ok = [c for c, v in results.items() if v]
        if channels and not ok:
            logger.warning("所有通知渠道发送失败: %s -> %s", getattr(schedule_job, "name", ""), results)
        return results

    async def send_inspection_result(self, schedule_job, task, summary: str = ""):
        """（兼容别名）按 schedule_job.notify_method 分发巡检结果通知。"""
        await self.dispatch_notify(schedule_job, task)
