# Alert delivery to Slack, Discord, Telegram and email.
#
# This module is pure delivery: it validates channel settings and sends one message. Choosing
# which channels receive an alert, and recording the outcome, lives in notification_service.
#
# Network targets are fixed per channel type (Slack and Discord webhook hosts, api.telegram.org)
# so a channel can never be pointed at an internal address. Secrets never appear in error text.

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


# A delivery or configuration problem whose message is safe to show to the user.
class NotifyError(Exception):
    pass


_LABELS = {
    "error_rate": "Error rate",
    "cost_usd": "Cost",
    "duration_ms": "Run time",
    "run_count": "Run count",
    "loop_count": "Loops",
    "secrets_blocked_count": "Secrets blocked",
}


def _plural(n: int, one: str, many: str) -> str:
    return f"{n:,} {one if n == 1 else many}"


def _trim(value: float, places: int = 1) -> str:
    return f"{value:.{places}f}".rstrip("0").rstrip(".")


# A length of time in words, for example "6 minutes", "3 hours" or "2 days".
def span(minutes: float) -> str:
    minutes = round(minutes)
    if minutes < 120:
        return _plural(minutes, "minute", "minutes")
    if minutes < 48 * 60:
        return _plural(round(minutes / 60), "hour", "hours")
    return _plural(round(minutes / 1440), "day", "days")


def _percent(value: float) -> str:
    return f"{_trim(value * 100)}%"


def _duration(ms: float) -> str:
    if ms < 1000:
        return f"{ms:,.0f} ms"
    seconds = _trim(ms / 1000)
    return f"{seconds} second" if seconds == "1" else f"{seconds} seconds"


def _money(value: float) -> str:
    return f"${value:,.2f}" if value == 0 or value >= 0.01 else f"${value:.4f}"


# What was measured, as one sentence.
def _measured(metric: str, actual: float, window: str) -> str:
    n = int(actual)
    if metric == "error_rate":
        return f"{_percent(actual)} of runs failed in the last {window}."
    if metric == "duration_ms":
        return f"95% of runs finished within {_duration(actual)} in the last {window}."
    if metric == "cost_usd":
        return f"You spent {_money(actual)} in the last {window}."
    if metric == "run_count":
        started = "run started" if n == 1 else "runs started"
        return f"{n:,} {started} in the last {window}."
    if metric == "loop_count":
        times = "time" if n == 1 else "times"
        return (
            f"Agents repeated the same tool call 3 times in a row, {n:,} {times} "
            f"in the last {window}."
        )
    if metric == "secrets_blocked_count":
        removed = "secret was" if n == 1 else "secrets were"
        return f"{n:,} {removed} removed from run text in the last {window}."
    label = _LABELS.get(metric, metric.replace("_", " ").capitalize())
    return f"{label} was {actual:,.4g} in the last {window}."


def _threshold_text(metric: str, threshold: float) -> str:
    if metric == "error_rate":
        return _percent(threshold)
    if metric == "duration_ms":
        return _duration(threshold)
    if metric == "cost_usd":
        return _money(threshold)
    return f"{threshold:,.4g}"


# The threshold as one sentence. "Below" and "at most" rules fire on a drop, so they say so.
def _threshold_sentence(metric: str, operator: str, threshold: float) -> str:
    value = _threshold_text(metric, threshold)
    if operator == "gte":
        return f"The threshold is {value} or more."
    if operator == "lt":
        return f"The alert fires when it drops below {value}."
    if operator == "lte":
        return f"The alert fires when it drops to {value} or less."
    return f"The threshold is {value}."


@dataclass(frozen=True)
class AlertMessage:
    title: str
    summary: str
    fired_at: datetime
    url: str
    # The words on the link back to the dashboard.
    link_text: str
    # The line that names the agent, or empty when the title already does.
    scope: str = ""
    # Advice that follows the summary.
    note: str = ""
    is_test: bool = False
    # "alert" (a rule fired), "silent" (an agent went quiet) or "recovered" (it is back).
    kind: str = "alert"


# Base address for links in messages. APP_URL wins when it was set explicitly; otherwise the
# API address, which serves the bundled dashboard.
def dashboard_url() -> str:
    base = settings.APP_URL if "APP_URL" in settings.model_fields_set else settings.API_URL
    return base.rstrip("/")


def build_message(rule: dict[str, Any], actual: float, threshold: float) -> AlertMessage:
    metric = rule["metric"]
    agent = rule.get("agent_id")
    name = rule.get("name") or f"{_LABELS.get(metric, metric.replace('_', ' ').capitalize())} alert"
    window = span(rule.get("window_minutes") or 60)
    summary = " ".join(
        (
            _measured(metric, actual, window),
            _threshold_sentence(metric, rule["operator"], threshold),
        )
    )
    return AlertMessage(
        title=f"{name} on {agent}" if agent else f"{name} on all agents",
        summary=summary,
        scope=f"Agent: {agent}" if agent else "Agents: all",
        fired_at=datetime.now(UTC),
        url=f"{dashboard_url()}/agents/{agent}" if agent else f"{dashboard_url()}/alerts",
        link_text="See the runs" if agent else "Open the alerts page",
    )


def test_message() -> AlertMessage:
    return AlertMessage(
        title="Test message",
        summary="This is a test from AgentMetrics. If you can read it, this channel works.",
        fired_at=datetime.now(UTC),
        url=f"{dashboard_url()}/alerts",
        link_text="Open the alerts page",
        is_test=True,
    )


def _stamp(m: AlertMessage) -> str:
    return m.fired_at.strftime("%Y-%m-%d %H:%M UTC")


# The lines under the title, in the order every channel shows them.
def _details(m: AlertMessage) -> list[str]:
    return [line for line in (m.scope, f"Time: {_stamp(m)}") if line]


def _need(config: dict[str, Any], key: str) -> str:
    value = config.get(key)
    if not isinstance(value, str) or not value.strip():
        raise NotifyError(f"{key} is required")
    return value.strip()


def validate_config(channel_type: str, config: dict[str, Any]) -> dict[str, Any]:
    if channel_type == "slack":
        url = _need(config, "webhook_url")
        if not url.startswith(_SLACK_PREFIXES):
            raise NotifyError(
                "That is not a Slack webhook URL. It should start with https://hooks.slack.com/."
            )
        return {"webhook_url": url}
    if channel_type == "discord":
        url = _need(config, "webhook_url")
        if not url.startswith(_DISCORD_PREFIXES):
            raise NotifyError(
                "That is not a Discord webhook URL. It should start with https://discord.com/api/webhooks/."
            )
        return {"webhook_url": url}
    if channel_type == "telegram":
        token = _need(config, "bot_token")
        chat = str(config.get("chat_id", "")).strip()
        if not _TELEGRAM_TOKEN.match(token):
            raise NotifyError(
                "That is not a Telegram bot token. Copy the whole token from @BotFather."
            )
        if not _TELEGRAM_CHAT.match(chat):
            raise NotifyError(
                "The chat ID must be a number, such as 123456789, or a channel name such as @myalerts."
            )
        return {"bot_token": token, "chat_id": chat}
    if channel_type == "email":
        raw = config.get("to")
        recipients = [r.strip() for r in raw.split(",")] if isinstance(raw, str) else raw
        if not isinstance(recipients, list) or not recipients:
            raise NotifyError(f"Add 1 to {_MAX_RECIPIENTS} email addresses.")
        recipients = [str(r).strip() for r in recipients if str(r).strip()]
        if not recipients or len(recipients) > _MAX_RECIPIENTS:
            raise NotifyError(f"Add 1 to {_MAX_RECIPIENTS} email addresses.")
        bad = [r for r in recipients if not _EMAIL.match(r)]
        if bad:
            raise NotifyError(f"{bad[0]} is not a valid email address.")
        return {"to": recipients}
    raise NotifyError(f"Unknown channel type: {channel_type}")


def email_available() -> bool:
    return bool(settings.SMTP_HOST)


# The config as the dashboard may see it: targets stay readable, secrets are cut short.
def mask_config(channel_type: str, config: dict[str, Any]) -> dict[str, Any]:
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


def _clip(text: str, limit: int = 160) -> str:
    return " ".join(text.split())[:limit]


# What usually causes a refusal with these status codes.
_REFUSED_HINTS = {
    "Slack": "The webhook may have been deleted. Create a new one.",
    "Discord": "The webhook may have been deleted. Create a new one.",
    "Telegram": "Check the bot token and the chat ID.",
}


def _post(url: str, payload: dict[str, Any], service: str) -> None:
    try:
        resp = httpx.post(url, json=payload, timeout=_TIMEOUT, follow_redirects=False)
    except httpx.TimeoutException as exc:
        raise NotifyError(
            f"{service} did not respond within {int(_TIMEOUT)} seconds. Try again."
        ) from exc
    except httpx.HTTPError as exc:
        # The exception text can contain the URL (and so the secret); log only its type.
        logger.warning("[notify] could not reach %s: %s", service, type(exc).__name__)
        raise NotifyError(
            f"Could not connect to {service}. Check that this server can reach the internet."
        ) from exc
    if 200 <= resp.status_code < 300:
        return
    detail = ""
    try:
        body = resp.json()
        detail = str(body.get("description") or body.get("message") or "")
    except ValueError:
        detail = resp.text
    message = f"{service} refused the message ({resp.status_code})"
    if detail:
        message += f": {_clip(detail).rstrip('.')}"
    hint = _REFUSED_HINTS.get(service) if resp.status_code in (401, 403, 404) else None
    raise NotifyError(f"{message}. {hint}" if hint else f"{message}.")


def _slack_escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _send_slack(config: dict[str, Any], m: AlertMessage) -> None:
    body = _slack_escape(" ".join(part for part in (m.summary, m.note) if part))
    blocks: list[dict[str, Any]] = [
        {"type": "header", "text": {"type": "plain_text", "text": m.title[:150]}},
        {"type": "section", "text": {"type": "mrkdwn", "text": body}},
        {
            "type": "context",
            "elements": [{"type": "mrkdwn", "text": _slack_escape("\n".join(_details(m)))}],
        },
        {
            "type": "actions",
            "elements": [
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": m.link_text},
                    "url": m.url,
                }
            ],
        },
    ]
    # The top-level text is mrkdwn, so it needs the escaping that the plain_text header must not have.
    fallback = f"{_slack_escape(m.title)}: {_slack_escape(m.summary)}"
    _post(config["webhook_url"], {"text": fallback, "blocks": blocks}, "Slack")


def _send_discord(config: dict[str, Any], m: AlertMessage) -> None:
    text = " ".join(part for part in (m.summary, m.note) if part)
    embed = {
        "title": m.title[:256],
        "url": m.url,
        "description": "\n\n".join([text, *_details(m)[:-1]])[:4096],
        "color": 0x71717A if m.is_test else 0x5B5BD6 if m.kind == "recovered" else 0xDC2626,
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
    lines = [f"<b>{esc(m.title)}</b>", esc(m.summary)]
    if m.note:
        lines.append(esc(m.note))
    lines.append("")
    lines.extend(esc(line) for line in _details(m))
    # Telegram rejects inline buttons that point at localhost, so the link is plain text.
    lines.append(f"{esc(m.link_text)}: {esc(m.url)}")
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
        raise NotifyError("Email is not set up. Add the SMTP settings to the server first.")
    sender = settings.SMTP_FROM or settings.SMTP_USER or f"agentmetrics@{host}"
    msg = EmailMessage()
    # Header values must be single-line or a rule name could inject extra headers.
    msg["Subject"] = " ".join(f"[AgentMetrics] {m.title}".split())
    msg["From"] = sender
    msg["To"] = ", ".join(config["to"])
    paragraphs = [m.title, m.summary]
    if m.note:
        paragraphs.append(m.note)
    paragraphs.append("\n".join(_details(m)))
    paragraphs.append(f"{m.link_text}: {m.url}")
    msg.set_content("\n\n".join(paragraphs) + "\n")
    esc = html.escape
    body = "".join(
        f'<p style="margin:0 0 12px;font-size:14px">{esc(part)}</p>'
        for part in (m.summary, m.note)
        if part
    )
    details = "<br>".join(esc(line) for line in _details(m))
    msg.add_alternative(
        f"""<div style="font-family:-apple-system,Segoe UI,Helvetica,sans-serif;color:#09090b;max-width:480px">
<p style="font-size:16px;font-weight:600;margin:0 0 12px">{esc(m.title)}</p>
{body}<p style="margin:0 0 16px;font-size:13px;color:#52525b">{details}</p>
<p style="margin:0"><a href="{esc(m.url)}" style="color:#5b5bd6">{esc(m.link_text)}</a></p></div>""",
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


# Deliver one message. Raises NotifyError (safe to display) on any failure.
def send(channel_type: str, config: dict[str, Any], message: AlertMessage) -> None:
    sender = _SENDERS.get(channel_type)
    if sender is None:
        raise NotifyError(f"Unknown channel type: {channel_type}")
    sender(config, message)
