"""统一 SMTP 投递（notify / 计划报告 / 全局综合报告 / 测试邮件共用单一实现）。

同步函数：调用方经 asyncio.to_thread 执行，避免阻塞事件循环。
异常向上抛，由各调用方自行 catch 记日志并决定返回值语义。
"""

import logging
import smtplib
import ssl
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr
from typing import List, Optional

logger = logging.getLogger(__name__)


def _inline_css(html_body: str) -> str:
    """premailer CSS 内联：163/Gmail/QQ 等 Webmail 会删 <style> 标签，
    需提前转为 inline style；失败降级发送原始 HTML。"""
    try:
        import logging as _logging
        import premailer
        import cssutils
        # cssutils.log 是 ErrorHandler（无 CRITICAL 属性），setLevel 收 logging 级别常量
        cssutils.log.setLevel(_logging.CRITICAL)
        return premailer.transform(html_body, keep_style_tags=False, strip_important=False)
    except Exception as e:
        logger.warning("CSS 内联失败（降级发送原始 HTML）: %s", e)
        return html_body


def _deliver(subject: str, body: str, subtype: str, to_list: List[str],
             host: str, port: int, frm: str, user: str, pw: str, tls_off: bool,
             timeout: int = 30, from_name: Optional[str] = None) -> None:
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = formataddr((from_name, frm)) if from_name else frm
    msg["To"] = ", ".join(to_list)
    msg.attach(MIMEText(body, subtype, "utf-8"))

    ctx = ssl.create_default_context()   # 校验证书链+主机名，防 SMTP 凭据被 MITM 截获
    if port == 465:
        server = smtplib.SMTP_SSL(host, port, timeout=timeout, context=ctx)
    else:
        server = smtplib.SMTP(host, port, timeout=timeout)
        if not tls_off:  # smtp_tls_mode=off 允许内网明文网关；默认强制 STARTTLS
            server.starttls(context=ctx)
    try:
        if user and pw:
            server.login(user, pw)
        # strip 收件人（"a@x, b@y" 带空格会被服务器拒收）
        # N4：区分全部拒收与部分拒收——部分拒收记成功并告警清单，避免整体失败
        # 触发自愈重发导致已收件人收到重复邮件；仅全部拒收才抛异常
        recipients = [x.strip() for x in to_list if x.strip()]
        if not recipients:
            raise smtplib.SMTPException("无有效收件人")
        refused = server.sendmail(frm, recipients, msg.as_string())
        if refused:
            refused_list = list(refused)
            if len(refused) >= len(recipients):
                logger.error("全部收件人被拒收: %s", refused_list)
                raise smtplib.SMTPException(f"全部收件人被拒收: {refused_list}")
            logger.warning(
                "部分收件人被拒收（已送达其余 %d 人，不重发）: %s",
                len(recipients) - len(refused), refused_list)
    finally:
        server.quit()


def deliver_html(subject: str, html_body: str, to_list: List[str],
                 host: str, port: int, frm: str, user: str, pw: str, tls_off: bool,
                 timeout: int = 30, from_name: Optional[str] = None,
                 inline_css: bool = True) -> None:
    """投递 HTML 邮件（默认先做 CSS 内联）。异常向上抛。"""
    if inline_css:
        html_body = _inline_css(html_body)
    _deliver(subject, html_body, "html", to_list, host, port, frm, user, pw,
             tls_off, timeout=timeout, from_name=from_name)


def deliver_plain(subject: str, text_body: str, to_list: List[str],
                  host: str, port: int, frm: str, user: str, pw: str, tls_off: bool,
                  timeout: int = 30, from_name: Optional[str] = None) -> None:
    """投递纯文本邮件（测试邮件用）。异常向上抛。"""
    _deliver(subject, text_body, "plain", to_list, host, port, frm, user, pw,
             tls_off, timeout=timeout, from_name=from_name)
