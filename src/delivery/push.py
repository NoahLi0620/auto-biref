"""日报推送模块

支持两种渠道：
1. Server 酱 (微信推送) — https://sctapi.ftqq.com
2. SMTP 邮件
"""

import logging
import os
import smtplib
from email.mime.text import MIMEText
from pathlib import Path
from typing import Optional

import requests
import yaml

logger = logging.getLogger("delivery.push")

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
CONFIG_PATH = PROJECT_ROOT / "config" / "push.yaml"


def _load_config() -> dict:
    if not CONFIG_PATH.exists():
        logger.warning("推送配置不存在: %s", CONFIG_PATH)
        return {}
    with open(CONFIG_PATH, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


# ── Server 酱 ────────────────────────────────────

def push_serverchan(title: str, content: str) -> bool:
    """通过 Server 酱推送到微信。

    SendKey 优先从环境变量 SCT_SEND_KEY 读取，其次读 push.yaml。
    """
    send_key = os.getenv("SCT_SEND_KEY")
    if not send_key:
        cfg = _load_config().get("serverchan", {})
        send_key = cfg.get("send_key", "")

    if not send_key or send_key == "your_sct_key_here":
        logger.info("Server 酱 SendKey 未配置，跳过")
        return False

    try:
        resp = requests.post(
            f"https://sctapi.ftqq.com/{send_key}.send",
            data={"title": title[:32], "desp": content[:65536]},
            timeout=15,
        )
        data = resp.json()
        if data.get("code") == 0:
            logger.info("Server 酱推送成功")
            return True
        else:
            logger.error("Server 酱推送失败: %s", data)
            return False
    except Exception as e:
        logger.error("Server 酱推送异常: %s", e)
        return False


# ── 邮件 ─────────────────────────────────────────

def push_email(subject: str, body: str, to_addrs: Optional[list[str]] = None) -> bool:
    """通过 SMTP 发送邮件。

    SMTP 配置从环境变量读取：
    - SMTP_HOST / SMTP_PORT / SMTP_USER / SMTP_PASS / SMTP_TO
    也支持 push.yaml 中的 email 段。
    """
    cfg = _load_config().get("email", {})

    host = os.getenv("SMTP_HOST") or cfg.get("host", "")
    port = int(os.getenv("SMTP_PORT") or cfg.get("port", 465))
    user = os.getenv("SMTP_USER") or cfg.get("user", "")
    password = os.getenv("SMTP_PASS") or cfg.get("password", "")
    default_to = os.getenv("SMTP_TO") or cfg.get("to", "")

    if not host or not user or not password:
        logger.info("SMTP 邮件配置不完整，跳过")
        return False

    recipients = to_addrs or [default_to]
    if not recipients or recipients == [""]:
        logger.info("邮件收件人未配置，跳过")
        return False

    try:
        msg = MIMEText(body, "plain", "utf-8")
        msg["Subject"] = subject
        msg["From"] = user
        msg["To"] = ", ".join(recipients)

        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=15) as smtp:
                smtp.login(user, password)
                smtp.sendmail(user, recipients, msg.as_string())
        else:
            with smtplib.SMTP(host, port, timeout=15) as smtp:
                smtp.starttls()
                smtp.login(user, password)
                smtp.sendmail(user, recipients, msg.as_string())

        logger.info("邮件发送成功: %s", recipients)
        return True
    except Exception as e:
        logger.error("邮件发送失败: %s", e)
        return False


# ── 统一入口 ─────────────────────────────────────

def push_daily(report_md: str) -> dict[str, bool]:
    """推送日报到所有已配置渠道"""
    # 提取标题（第一行）
    title = report_md.split("\n")[0].lstrip("#").strip()

    results = {
        "serverchan": push_serverchan(title, report_md),
        "email": push_email(f"[上海雷达] {title}", report_md),
    }

    succeeded = [k for k, v in results.items() if v]
    if succeeded:
        logger.info("推送成功渠道: %s", succeeded)
    else:
        logger.info("无渠道推送成功（检查配置）")

    return results
