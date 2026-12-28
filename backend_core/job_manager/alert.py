"""失败/超时告警：企业微信 + 邮件。

说明：EmailService.send_report_email 强制要求附件，告警为纯正文邮件，
故此处复用其 SMTPConfig 与发件配置解析逻辑，自行用 smtplib 发送无附件邮件。
"""

from __future__ import annotations

import logging
import os
import smtplib
from email.mime.text import MIMEText
from email.utils import formataddr
from html import escape
from typing import Callable, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

WechatSender = Callable[[List[str], str], bool]
EmailSender = Callable[[List[str], str, str], bool]


def _split(raw: Optional[str]) -> List[str]:
    return [x.strip() for x in (raw or "").split(",") if x.strip()]


def resolve_recipients(job) -> Dict[str, List[str]]:
    """任务级 alert_config 优先，其次全局环境变量。"""
    cfg = job.alert_config or {}
    wechat = [str(x) for x in (cfg.get("wechat_users") or []) if str(x).strip()]
    emails = [str(x) for x in (cfg.get("emails") or []) if str(x).strip()]
    return {
        "wechat_users": wechat or _split(os.getenv("JOB_ALERT_WECHAT_USERS")),
        "emails": emails or _split(os.getenv("JOB_ALERT_EMAILS")),
    }


def build_message(run, job) -> Tuple[str, str]:
    status_text = {"failed": "失败", "timeout": "超时"}.get(run.status, run.status)
    subject = f"[定时任务{status_text}] {run.job_name or job.name}"
    dur = f"{(run.duration_ms or 0) / 1000:.1f}s"
    lines = [
        f"任务：{run.job_name or job.name}（{run.job_key}）",
        f"节点：{run.owner_node}",
        f"触发方式：{run.trigger_source}",
        f"状态：{status_text}    耗时：{dur}",
        f"错误：{(run.error_message or '-')[:500]}",
    ]
    tail = (run.log_tail or "").strip()
    if tail:
        lines.append(f"日志尾部：{tail[:500]}")
    return subject, "\n".join(lines)


# ───────────── 默认发送器 ─────────────


def _default_wechat(users: List[str], text: str) -> bool:
    from backend_core.wechat.wechat_service import WeChatService

    return bool(WeChatService().send_text_message(users, text))


def _smtp_config():
    from backend_api.database import SessionLocal
    from backend_api.services.email_service import SMTPConfig

    db = SessionLocal()
    try:
        from backend_api.models import EmailSenderConfig

        row = db.query(EmailSenderConfig).filter(EmailSenderConfig.id == 1).first()
        if row and row.host and row.username:
            return SMTPConfig(
                host=str(row.host), port=int(row.port), username=str(row.username),
                password=str(row.password) if row.password else "", use_tls=bool(row.use_tls),
                from_email=str(row.from_email) if row.from_email else str(row.username),
                from_name=str(row.from_name) if row.from_name else "股票分析系统",
            )
    except Exception as e:
        logger.warning("读取发件配置失败，回退环境变量: %s", e)
    finally:
        db.close()
    from backend_api.config import SMTP_CONFIG

    return SMTPConfig(**{k: SMTP_CONFIG[k] for k in
                         ("host", "port", "username", "password", "use_tls", "from_email", "from_name")})


def _default_email(to: List[str], subject: str, body: str) -> bool:
    cfg = _smtp_config()
    msg = MIMEText(f"<pre>{escape(body)}</pre>", "html", "utf-8")
    from_email = (cfg.from_email or cfg.username or "").strip()
    msg["From"] = formataddr(((cfg.from_name or from_email), from_email))
    msg["To"] = ", ".join(to)
    msg["Subject"] = subject
    if cfg.port == 465:
        server = smtplib.SMTP_SSL(cfg.host, cfg.port, timeout=30)
    else:
        server = smtplib.SMTP(cfg.host, cfg.port, timeout=30)
        if cfg.use_tls:
            server.starttls()
    with server:
        server.login(cfg.username, cfg.password)
        server.send_message(msg)
    return True


def _dispatch(job, subject: str, text: str, wechat: Optional[WechatSender],
              email: Optional[EmailSender]) -> Dict[str, object]:
    """按任务通道发送，逐通道吞掉异常。返回 {channel: bool|None, errors: {}}。"""
    rcpt = resolve_recipients(job)
    channels = list(job.alert_channels or [])
    result: Dict[str, object] = {"wechat": None, "email": None, "errors": {}}
    if "wechat" in channels:
        try:
            if not rcpt["wechat_users"]:
                raise ValueError("未配置企微接收人")
            result["wechat"] = bool((wechat or _default_wechat)(rcpt["wechat_users"], text))
        except Exception as e:
            result["wechat"] = False
            result["errors"]["wechat"] = str(e)  # type: ignore[index]
            logger.warning("企微告警发送失败: %s", e)
    if "email" in channels:
        try:
            if not rcpt["emails"]:
                raise ValueError("未配置邮件接收人")
            result["email"] = bool((email or _default_email)(rcpt["emails"], subject, text))
        except Exception as e:
            result["email"] = False
            result["errors"]["email"] = str(e)  # type: ignore[index]
            logger.warning("邮件告警发送失败: %s", e)
    return result


def send_failure_alert(db, run, job, *, wechat: Optional[WechatSender] = None,
                       email: Optional[EmailSender] = None) -> bool:
    """仅 failed/timeout 且启用告警且未发送过时发送；至少一个通道成功才算已告警。"""
    if run.status not in ("failed", "timeout") or not job.alert_enabled or run.alert_sent:
        return False
    subject, text = build_message(run, job)
    res = _dispatch(job, subject, text, wechat, email)
    if res["wechat"] or res["email"]:
        run.alert_sent = True
        db.commit()
        return True
    return False


def send_test_alert(job, *, wechat: Optional[WechatSender] = None,
                    email: Optional[EmailSender] = None) -> Dict[str, object]:
    subject = f"[定时任务测试告警] {job.name}"
    text = f"这是一条测试告警\n任务：{job.name}（{job.job_key}）\n节点：{job.owner_node}"
    return _dispatch(job, subject, text, wechat, email)
