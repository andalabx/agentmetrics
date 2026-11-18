"""Alert delivery to Slack, Discord, Telegram and email.

This module is pure delivery: it validates channel settings and sends one message. Choosing
which channels receive an alert, and recording the outcome, lives in notification_service.

Network targets are fixed per channel type (Slack and Discord webhook hosts, api.telegram.org)
so a channel can never be pointed at an internal address. Secrets never appear in error text.
"""

import html
import logging
import re
import smtplib
import ssl
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from email.message import EmailMessage
from typing import Any

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

CHANNEL_TYPES = ("slack", "discord", "telegram", "email")

_TIMEOUT = 8.0
_SLACK_PREFIXES = ("https://hooks.slack.com/", "https://hooks.slack-gov.com/")
_DISCORD_PREFIXES = (
    "https://discord.com/api/webhooks/",
    "https://discordapp.com/api/webhooks/",
    "https://canary.discord.com/api/webhooks/",
    "https://ptb.discord.com/api/webhooks/",
)
_TELEGRAM_TOKEN = re.compile(r"^\d{5,}:[A-Za-z0-9_-]{30,}$")
_TELEGRAM_CHAT = re.compile(r"^(-?\d{1,20}|@[A-Za-z][A-Za-z0-9_]{4,31})$")
_EMAIL = re.compile(r"^[^@\s,;<>]{1,64}@[^@\s,;<>]{1,255}\.[A-Za-z]{2,}$")
_MAX_RECIPIENTS = 5


class NotifyError(Exception):
    """A delivery or configuration problem whose message is safe to show to the user."""


# ── message ─────────────────────────────────────────────────────────────────────────────────

_METRICS: dict[str, tuple[str, Callable[[float], str]]] = {
    "error_rate": ("Error rate", lambda v: f"{v * 100:.1f}%"),
    "cost_usd": ("Cost", lambda v: f"${v:.4f}"),
    "duration_ms": ("p95 latency", lambda v: f"{v:,.0f} ms"),
    "run_count": ("Run count", lambda v: f"{int(v):,}"),
    "loop_count": ("Loops / retries", lambda v: f"{int(v):,}"),
    "secrets_blocked_count": ("Secrets blocked", lambda v: f"{int(v):,}"),
}
_OPERATORS = {"gt": ">", "gte": "≥", "lt": "<", "lte": "≤"}


def _fmt(metric: str, value: float) -> str:
    entry = _METRICS.get(metric)
    return entry[1](value) if entry else f"{value:.4f}"


@dataclass(frozen=True)
class AlertMessage:
    title: str
    metric: str
    value: str
    condition: str
    scope: str
    window: str
    fired_at: datetime
    url: str
    is_test: bool = False


def dashboard_url() -> str:
    """Base address for links in messages. APP_URL wins when it was set explicitly; otherwise the
    API address, which serves the bundled dashboard."""
    base = settings.APP_URL if "APP_URL" in settings.model_fields_set else settings.API_URL
    return base.rstrip("/")


def build_message(rule: dict[str, Any], actual: float, threshold: float) -> AlertMessage:
    metric = rule["metric"]
    label = _METRICS.get(metric, (metric.replace("_", " ").title(), None))[0]
    agent = rule.get("agent_id")
    return AlertMessage(
        title=rule.get("name") or f"{label} alert",
        metric=label,
        value=_fmt(metric, actual),
        condition=f"{_OPERATORS.get(rule['operator'], rule['operator'])} {_fmt(metric, threshold)}",
        scope=agent or "All agents",
        window=f"{rule.get('window_minutes') or 60} min",
        fired_at=datetime.now(UTC),
        url=f"{dashboard_url()}/agents/{agent}" if agent else f"{dashboard_url()}/alerts",
    )


def test_message() -> AlertMessage:
    return AlertMessage(
        title="Test notification",
        metric="Error rate",
        value="12.0%",
        condition="> 10.0%",
        scope="All agents",
        window="60 min",
        fired_at=datetime.now(UTC),
        url=f"{dashboard_url()}/alerts",
        is_test=True,
    )


def _stamp(m: AlertMessage) -> str:
    return m.fired_at.strftime("%Y-%m-%d %H:%M UTC")


# ── validation ──────────────────────────────────────────────────────────────────────────────


def _need(config: dict[str, Any], key: str) -> str:
    value = config.get(key)
    if not isinstance(value, str) or not value.strip():
        raise NotifyError(f"{key} is required")
    return value.strip()


def validate_config(channel_type: str, config: dict[str, Any]) -> dict[str, Any]:
    """Return the normalised config for a channel type or raise NotifyError."""
    if channel_type == "slack":
        url = _need(config, "webhook_url")
        if not url.startswith(_SLACK_PREFIXES):
            raise NotifyError("Use a Slack incoming webhook URL (https://hooks.slack.com/...)")
        return {"webhook_url": url}
    if channel_type == "discord":
        url = _need(config, "webhook_url")
        if not url.startswith(_DISCORD_PREFIXES):
            raise NotifyError("Use a Discord webhook URL (https://discord.com/api/webhooks/...)")
        return {"webhook_url": url}
    if channel_type == "telegram":
        token = _need(config, "bot_token")
        chat = str(config.get("chat_id", "")).strip()
        if not _TELEGRAM_TOKEN.match(token):
            raise NotifyError("That does not look like a Telegram bot token (123456:ABC...)")
        if not _TELEGRAM_CHAT.match(chat):
            raise NotifyError("chat_id must be a number (e.g. -1001234567890) or @channelname")
        return {"bot_token": token, "chat_id": chat}
    if channel_type == "email":
        raw = config.get("to")
        recipients = [r.strip() for r in raw.split(",")] if isinstance(raw, str) else raw
        if not isinstance(recipients, list) or not recipients:
            raise NotifyError("Add at least one recipient")
        recipients = [str(r).strip() for r in recipients if str(r).strip()]
        if not recipients or len(recipients) > _MAX_RECIPIENTS:
            raise NotifyError(f"Use between 1 and {_MAX_RECIPIENTS} recipients")
        bad = [r for r in recipients if not _EMAIL.match(r)]
        if bad:
            raise NotifyError(f"Not a valid email address: {bad[0]}")
        return {"to": recipients}
    raise NotifyError(f"Unknown channel type: {channel_type}")


def email_available() -> bool:
    return bool(settings.SMTP_HOST)


def mask_config(channel_type: str, config: dict[str, Any]) -> dict[str, Any]:
    """The config as the dashboard may see it: targets stay readable, secrets are cut short."""
    if channel_type in ("slack", "discord"):
        url = str(config.get("webhook_url", ""))
        host = url.split("/")[2] if url.count("/") >= 2 else ""
        return {"webhook_url": f"https://{host}/…{url[-4:]}" if host else ""}
    if channel_type == "telegram":
        token = str(config.get("bot_token", ""))
        return {
            "bot_token": f"{token.split(':')[0]}:…{token[-4:]}",
            "chat_id": config.get("chat_id", ""),
        }
    return dict(config)


# ── transport ───────────────────────────────────────────────────────────────────────────────


def _clip(text: str, limit: int = 160) -> str:
    return " ".join(text.split())[:limit]


def _post(url: str, payload: dict[str, Any], service: str) -> None:
    try:
        resp = httpx.post(url, json=payload, timeout=_TIMEOUT, follow_redirects=False)
    except httpx.TimeoutException as exc:
        raise NotifyError(f"{service} did not answer within {int(_TIMEOUT)}s") from exc
    except httpx.HTTPError as exc:
        # The exception text can contain the URL (and so the secret); report only its type.
        raise NotifyError(f"Could not reach {service} ({type(exc).__name__})") from exc
    if 200 <= resp.status_code < 300:
        return
    detail = ""
    try:
        body = resp.json()
        detail = str(body.get("description") or body.get("message") or "")
    except ValueError:
        detail = resp.text
    raise NotifyError(
        f"{service} rejected the message ({resp.status_code}): {_clip(detail)}".rstrip(": ")
    )


def _slack_escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _send_slack(config: dict[str, Any], m: AlertMessage) -> None:
    head = "Test notification" if m.is_test else f"Alert: {m.title}"
    fields = [
        ("Metric", m.metric),
        ("Value", m.value),
        ("Condition", m.condition),
        ("Scope", _slack_escape(m.scope)),
    ]
    blocks: list[dict[str, Any]] = [
        {"type": "header", "text": {"type": "plain_text", "text": head[:150]}},
        {
            "type": "section",
            "fields": [{"type": "mrkdwn", "text": f"*{k}*\n{v}"} for k, v in fields],
        },
        {
            "type": "context",
            "elements": [{"type": "mrkdwn", "text": f"Window {m.window} · {_stamp(m)}"}],
        },
        {
            "type": "actions",
            "elements": [
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": "Open dashboard"},
                    "url": m.url,
                }
            ],
        },
    ]
    # The top-level text is mrkdwn, so it needs the escaping that the plain_text header must not have.
    fallback = f"{_slack_escape(head)}: {m.metric} {m.value} ({m.condition})"
    _post(config["webhook_url"], {"text": fallback, "blocks": blocks}, "Slack")


def _send_discord(config: dict[str, Any], m: AlertMessage) -> None:
    embed = {
        "title": ("Test notification" if m.is_test else f"Alert: {m.title}")[:256],
        "url": m.url,
        "color": 0x71717A if m.is_test else 0xDC2626,
        "fields": [
            {"name": "Metric", "value": m.metric, "inline": True},
            {"name": "Value", "value": m.value, "inline": True},
            {"name": "Condition", "value": m.condition, "inline": True},
            {"name": "Scope", "value": m.scope[:1024], "inline": True},
            {"name": "Window", "value": m.window, "inline": True},
        ],
        "footer": {"text": "AgentMetrics"},
        "timestamp": m.fired_at.isoformat(),
    }
    # allowed_mentions empty: a rule or agent name must never ping @everyone.
    _post(
        config["webhook_url"],
        {"embeds": [embed], "allowed_mentions": {"parse": []}},
        "Discord",
    )


def _send_telegram(config: dict[str, Any], m: AlertMessage) -> None:
    esc = html.escape
    head = "Test notification" if m.is_test else f"Alert: {esc(m.title)}"
    lines = [
        f"<b>{head}</b>",
        f"{esc(m.metric)}: <b>{esc(m.value)}</b> (threshold {esc(m.condition)})",
        f"Scope: {esc(m.scope)} · window {m.window}",
        _stamp(m),
    ]
    # Telegram rejects inline buttons that point at localhost, so the link is plain text.
    lines.append(esc(m.url))
    _post(
        f"https://api.telegram.org/bot{config['bot_token']}/sendMessage",
        {
            "chat_id": config["chat_id"],
            "text": "\n".join(lines),
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        },
        "Telegram",
    )


def _send_email(config: dict[str, Any], m: AlertMessage) -> None:
    host = settings.SMTP_HOST
    if not host:
        raise NotifyError("Email is not set up on this server (set AGENTMETRICS_SMTP_HOST)")
    sender = settings.SMTP_FROM or settings.SMTP_USER or f"agentmetrics@{host}"
    subject = "[AgentMetrics] Test notification" if m.is_test else f"[AgentMetrics] {m.title} fired"
    msg = EmailMessage()
    # Header values must be single-line or a rule name could inject extra headers.
    msg["Subject"] = " ".join(subject.split())
    msg["From"] = sender
    msg["To"] = ", ".join(config["to"])
    text = (
        f"{'Test notification' if m.is_test else m.title}\n\n"
        f"{m.metric}: {m.value} (threshold {m.condition})\n"
        f"Scope: {m.scope}\nWindow: {m.window}\nTime: {_stamp(m)}\n\n{m.url}\n"
    )
    msg.set_content(text)
    esc = html.escape
    msg.add_alternative(
        f"""<div style="font-family:-apple-system,Segoe UI,Helvetica,sans-serif;color:#09090b;max-width:480px">
<p style="font-size:16px;font-weight:600;margin:0 0 12px">{esc("Test notification" if m.is_test else m.title)}</p>
<table style="border-collapse:collapse;font-size:14px;width:100%">
<tr><td style="padding:6px 0;color:#52525b">{esc(m.metric)}</td><td style="padding:6px 0;text-align:right;font-family:monospace">{esc(m.value)}</td></tr>
<tr><td style="padding:6px 0;color:#52525b">Threshold</td><td style="padding:6px 0;text-align:right;font-family:monospace">{esc(m.condition)}</td></tr>
<tr><td style="padding:6px 0;color:#52525b">Scope</td><td style="padding:6px 0;text-align:right">{esc(m.scope)}</td></tr>
<tr><td style="padding:6px 0;color:#52525b">Window</td><td style="padding:6px 0;text-align:right">{esc(m.window)}</td></tr>
</table>
<p style="margin:16px 0 0"><a href="{esc(m.url)}" style="color:#5b5bd6">Open dashboard</a></p>
<p style="color:#a1a1aa;font-size:12px;margin:12px 0 0">{_stamp(m)}</p></div>""",
        subtype="html",
    )
    port = settings.SMTP_PORT
    try:
        if port == 465:
            server: smtplib.SMTP = smtplib.SMTP_SSL(
                host, port, timeout=10, context=ssl.create_default_context()
            )
        else:
            server = smtplib.SMTP(host, port, timeout=10)
        with server:
            if port != 465 and settings.SMTP_STARTTLS:
                server.starttls(context=ssl.create_default_context())
            if settings.SMTP_USER:
                server.login(settings.SMTP_USER, settings.SMTP_PASSWORD or "")
            server.send_message(msg)
    except (smtplib.SMTPException, OSError) as exc:
        raise NotifyError(
            f"Mail server error: {type(exc).__name__}: {_clip(str(exc), 120)}"
        ) from exc


_SENDERS: dict[str, Callable[[dict[str, Any], AlertMessage], None]] = {
    "slack": _send_slack,
    "discord": _send_discord,
    "telegram": _send_telegram,
    "email": _send_email,
}


def send(channel_type: str, config: dict[str, Any], message: AlertMessage) -> None:
    """Deliver one message. Raises NotifyError (safe to display) on any failure."""
    sender = _SENDERS.get(channel_type)
    if sender is None:
        raise NotifyError(f"Unknown channel type: {channel_type}")
    sender(config, message)
