"""Notification channels: CRUD, validation, delivery to each service, and alert dispatch."""

import smtplib
from typing import ClassVar

import httpx
import pytest
from app.config import settings
from app.models.channels import NotificationChannel
from app.models.organization import Organization
from app.services import alert_service, notifiers
from app.services.notification_service import dispatch_alert, migrate_legacy_slack

SLACK = "https://hooks.slack.com/services/T000/B000/abcdefSECRET1234"
DISCORD = "https://discord.com/api/webhooks/123456/SECRETtoken-abcd"
TG_TOKEN = "123456789:AAH_" + "x" * 30
RULE = {
    "name": "High error rate",
    "metric": "error_rate",
    "operator": "gt",
    "agent_id": None,
    "window_minutes": 60,
}


class Recorder:
    """Stands in for httpx.post and records what would have been sent."""

    def __init__(self, status=200, body=None):
        self.calls = []
        self.status = status
        self.body = body or {}

    def __call__(self, url, json=None, **kwargs):
        self.calls.append((url, json, kwargs))
        return httpx.Response(self.status, json=self.body, request=httpx.Request("POST", url))


@pytest.fixture
def http(monkeypatch):
    rec = Recorder()
    monkeypatch.setattr(httpx, "post", rec)
    return rec


def _create(client, kind, config, name="Chan"):
    return client.post("/v1/channels", json={"type": kind, "name": name, "config": config})


# ── CRUD and validation ───────────────────────────────────────────────────────────────────


def test_create_list_and_secrets_are_masked(client):
    r = _create(client, "slack", {"webhook_url": SLACK}, "Ops")
    assert r.status_code == 201, r.text
    assert "SECRET" not in r.text
    body = client.get("/v1/channels").json()
    assert [c["name"] for c in body["channels"]] == ["Ops"]
    assert body["channels"][0]["config"]["webhook_url"].endswith("1234")
    assert "SECRET" not in str(body)
    assert body["available"] == {"slack": True, "discord": True, "telegram": True, "email": False}


@pytest.mark.parametrize(
    ("kind", "config"),
    [
        ("slack", {"webhook_url": "https://evil.example/hooks.slack.com/x"}),
        ("slack", {"webhook_url": "http://hooks.slack.com/services/x"}),
        ("discord", {"webhook_url": "https://127.0.0.1/api/webhooks/1/x"}),
        ("telegram", {"bot_token": "nope", "chat_id": "1"}),
        ("telegram", {"bot_token": TG_TOKEN, "chat_id": "not a chat"}),
    ],
)
def test_invalid_targets_are_rejected(client, kind, config):
    assert _create(client, kind, config).status_code == 422


def test_unknown_type_rejected(client):
    assert _create(client, "sms", {"x": 1}).status_code == 422


def test_patch_keeps_secret_when_not_resent_and_toggles(client):
    cid = _create(client, "telegram", {"bot_token": TG_TOKEN, "chat_id": "42"}).json()["id"]
    r = client.patch(
        f"/v1/channels/{cid}", json={"config": {"chat_id": "-100777"}, "enabled": False}
    )
    assert r.status_code == 200, r.text
    assert r.json()["enabled"] is False and r.json()["config"]["chat_id"] == "-100777"
    assert r.json()["config"]["bot_token"].startswith("123456789:…")
    assert (
        client.patch(f"/v1/channels/{cid}", json={"config": {"chat_id": "bad id"}}).status_code
        == 422
    )


def test_delete_and_unknown_ids(client):
    cid = _create(client, "slack", {"webhook_url": SLACK}).json()["id"]
    assert client.delete(f"/v1/channels/{cid}").status_code == 204
    assert client.delete(f"/v1/channels/{cid}").status_code == 404
    assert client.patch("/v1/channels/not-a-uuid", json={"enabled": True}).status_code == 404


def test_channel_limit(client):
    for i in range(20):
        assert _create(client, "slack", {"webhook_url": SLACK}, f"c{i}").status_code == 201
    assert _create(client, "slack", {"webhook_url": SLACK}, "one too many").status_code == 409


# ── delivery per service ────────────────────────────────────────────────────────────────────


def test_slack_message_shape(client, http):
    cid = _create(client, "slack", {"webhook_url": SLACK}).json()["id"]
    r = client.post(f"/v1/channels/{cid}/test")
    assert r.json() == {"ok": True, "error": None}
    url, payload, kwargs = http.calls[0]
    assert url == SLACK and kwargs["follow_redirects"] is False
    kinds = [b["type"] for b in payload["blocks"]]
    assert kinds == ["header", "section", "context", "actions"]
    assert "Test notification" in payload["text"]
    ch = client.get("/v1/channels").json()["channels"][0]
    assert ch["last_status"] == "ok"
    assert ch["last_sent_at"].endswith("+00:00")  # marked UTC so browsers do not read it as local


def test_discord_embed_never_pings_everyone(client, http):
    cid = _create(client, "discord", {"webhook_url": DISCORD}).json()["id"]
    assert client.post(f"/v1/channels/{cid}/test").json()["ok"] is True
    _, payload, _ = http.calls[0]
    assert payload["allowed_mentions"] == {"parse": []}
    assert payload["embeds"][0]["fields"][1] == {"name": "Value", "value": "12.0%", "inline": True}


def test_telegram_message_goes_to_the_bot_api_with_escaped_html(client, http):
    cid = _create(client, "telegram", {"bot_token": TG_TOKEN, "chat_id": "-100123"}).json()["id"]
    assert client.post(f"/v1/channels/{cid}/test").json()["ok"] is True
    url, payload, _ = http.calls[0]
    assert url == f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage"
    assert payload["chat_id"] == "-100123" and payload["parse_mode"] == "HTML"
    message = notifiers.build_message({**RULE, "name": "<b>x</b> & y"}, 0.5, 0.1)
    notifiers.send("telegram", {"bot_token": TG_TOKEN, "chat_id": "1"}, message)
    assert "&lt;b&gt;x&lt;/b&gt; &amp; y" in http.calls[1][1]["text"]


def test_failures_are_reported_without_leaking_the_secret(client, monkeypatch):
    monkeypatch.setattr(httpx, "post", Recorder(404, {"message": "Unknown Webhook"}))
    cid = _create(client, "discord", {"webhook_url": DISCORD}).json()["id"]
    r = client.post(f"/v1/channels/{cid}/test").json()
    assert r["ok"] is False and "Unknown Webhook" in r["error"] and "SECRET" not in r["error"]

    def boom(url, **kwargs):
        raise httpx.ConnectError(f"connect failed for {url}")

    monkeypatch.setattr(httpx, "post", boom)
    r = client.post(f"/v1/channels/{cid}/test").json()
    assert r["ok"] is False and "SECRET" not in r["error"] and "ConnectError" in r["error"]
    ch = client.get("/v1/channels").json()["channels"][0]
    assert ch["last_status"] == "error" and ch["last_error"]


# ── email ───────────────────────────────────────────────────────────────────────────────────


def test_email_requires_smtp_on_the_server(client):
    r = _create(client, "email", {"to": "ops@example.com"})
    assert r.status_code == 400 and "SMTP" in r.json()["detail"]


class FakeSMTP:
    sent: ClassVar[list] = []
    logins: ClassVar[list] = []
    tls = False

    def __init__(self, host, port, timeout=None, **kwargs):
        self.host, self.port = host, port

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self, **kwargs):
        FakeSMTP.tls = True

    def login(self, user, password):
        FakeSMTP.logins.append((user, password))

    def send_message(self, msg):
        FakeSMTP.sent.append(msg)


def test_email_delivery(client, monkeypatch):
    monkeypatch.setattr(settings, "SMTP_HOST", "smtp.example.com")
    monkeypatch.setattr(settings, "SMTP_USER", "mailer")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "pw")
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    FakeSMTP.sent.clear()
    r = _create(client, "email", {"to": "a@example.com, b@example.com"})
    assert r.status_code == 201, r.text
    assert r.json()["config"]["to"] == ["a@example.com", "b@example.com"]
    assert client.get("/v1/channels").json()["available"]["email"] is True
    assert client.post(f"/v1/channels/{r.json()['id']}/test").json()["ok"] is True
    msg = FakeSMTP.sent[0]
    assert msg["To"] == "a@example.com, b@example.com"
    assert msg["Subject"] == "[AgentMetrics] Test notification"
    assert FakeSMTP.tls and FakeSMTP.logins == [("mailer", "pw")]
    assert msg.get_body(("html",)) is not None


def test_email_validation_and_header_injection(client, monkeypatch):
    monkeypatch.setattr(settings, "SMTP_HOST", "smtp.example.com")
    assert _create(client, "email", {"to": "not-an-email"}).status_code == 422
    assert (
        _create(
            client, "email", {"to": ",".join(f"u{i}@example.com" for i in range(6))}
        ).status_code
        == 422
    )
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    FakeSMTP.sent.clear()
    message = notifiers.build_message({**RULE, "name": "x\r\nBcc: victim@example.com"}, 0.5, 0.1)
    notifiers.send("email", {"to": ["a@example.com"]}, message)
    assert "\n" not in FakeSMTP.sent[0]["Subject"] and FakeSMTP.sent[0]["Bcc"] is None


# ── alert dispatch ────────────────────────────────────────────────────────────────────────────


def test_fired_alert_reaches_every_enabled_channel_and_records_failures(
    client, org, db, monkeypatch
):
    calls = []

    def post(url, json=None, **kwargs):
        calls.append(url)
        status = 500 if "discord" in url else 200
        return httpx.Response(status, json={"message": "boom"}, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", post)
    _create(client, "slack", {"webhook_url": SLACK}, "S")
    _create(client, "discord", {"webhook_url": DISCORD}, "D")
    off = _create(client, "telegram", {"bot_token": TG_TOKEN, "chat_id": "1"}, "T").json()["id"]
    client.patch(f"/v1/channels/{off}", json={"enabled": False})

    delivered = dispatch_alert(db, org.id, RULE, 0.5, 0.1)
    db.commit()
    assert delivered == 1
    assert len(calls) == 2 and not any("telegram" in c for c in calls)
    by_name = {c["name"]: c for c in client.get("/v1/channels").json()["channels"]}
    assert by_name["S"]["last_status"] == "ok"
    assert by_name["D"]["last_status"] == "error" and "boom" in by_name["D"]["last_error"]
    assert by_name["T"]["last_status"] is None


def test_alert_event_is_marked_notified_when_a_channel_accepts(client, org, db, monkeypatch):
    monkeypatch.setattr(httpx, "post", Recorder())
    _create(client, "slack", {"webhook_url": SLACK})
    for i in range(4):
        client.post("/v1/events", json={"trace_id": f"e{i}", "agent_id": "a", "status": "failed"})
    client.post(
        "/v1/alerts",
        json={
            "name": "errs",
            "metric": "error_rate",
            "operator": "gt",
            "threshold": 0.1,
            "window_minutes": 60,
        },
    )
    alert_service._last_realtime_eval.clear()
    alert_service.evaluate_alerts_for_org(str(org.id), db)
    history = client.get("/v1/alerts/history").json()
    assert history and all(e["notified"] for e in history if e["rule_name"] == "errs")


def test_legacy_slack_webhook_is_moved_into_a_channel(db, org):
    org.settings = {"slack_webhook": SLACK, "agent_names": {"a": "A"}}
    db.commit()
    assert migrate_legacy_slack(db) == 1
    db.refresh(org)
    assert "slack_webhook" not in org.settings and org.settings["agent_names"] == {"a": "A"}
    channel = db.query(NotificationChannel).one()
    assert channel.type == "slack" and channel.config == {"webhook_url": SLACK}
    assert migrate_legacy_slack(db) == 0
    assert db.query(Organization).count() == 1


# ── audit: secrets, escaping, limits, failure isolation ────────────────────────────────────────────


def test_request_urls_do_not_reach_the_logs(caplog):
    """httpx logs each request URL at INFO, and for Slack, Discord and Telegram the URL is the secret."""
    import logging

    from app.main import _configure_logging

    _configure_logging()
    transport = httpx.MockTransport(lambda request: httpx.Response(200))
    with caplog.at_level(logging.INFO), httpx.Client(transport=transport) as c:
        c.post(SLACK, json={})
        c.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage", json={})
    assert "SECRET" not in caplog.text and TG_TOKEN not in caplog.text


def test_slack_header_is_not_html_escaped_but_fallback_text_is(http):
    message = notifiers.build_message({**RULE, "name": "R&D <team>"}, 0.5, 0.1)
    notifiers.send("slack", {"webhook_url": SLACK}, message)
    payload = http.calls[0][1]
    assert (
        payload["blocks"][0]["text"]["text"] == "Alert: R&D <team>"
    )  # plain_text shows it as typed
    assert payload["text"].startswith("Alert: R&amp;D &lt;team&gt;")  # mrkdwn needs it escaped


def test_longest_possible_messages_stay_inside_service_limits(http):
    rule = {**RULE, "name": "n" * 100, "agent_id": "a" * 255}
    message = notifiers.build_message(rule, 123456789.123, 0.1)
    notifiers.send("slack", {"webhook_url": SLACK}, message)
    notifiers.send("discord", {"webhook_url": DISCORD}, message)
    notifiers.send("telegram", {"bot_token": TG_TOKEN, "chat_id": "1"}, message)
    slack, discord, telegram = (c[1] for c in http.calls)
    assert len(slack["blocks"][0]["text"]["text"]) <= 150
    assert all(len(f["text"]) <= 2000 for f in slack["blocks"][1]["fields"])
    embed = discord["embeds"][0]
    assert len(embed["title"]) <= 256 and all(len(f["value"]) <= 1024 for f in embed["fields"])
    assert (
        sum(
            len(embed["title"]) + sum(len(f["name"]) + len(f["value"]) for f in embed["fields"])
            for _ in [0]
        )
        <= 6000
    )
    assert len(telegram["text"]) <= 4096


def test_one_crashing_sender_does_not_stop_the_others(client, org, db, monkeypatch):
    sent = []

    def flaky(channel_type, config, message):
        if channel_type == "slack":
            raise RuntimeError("bug in the slack sender")
        sent.append(channel_type)

    monkeypatch.setattr(notifiers, "send", flaky)
    _create(client, "slack", {"webhook_url": SLACK}, "S")
    _create(client, "discord", {"webhook_url": DISCORD}, "D")
    assert dispatch_alert(db, org.id, RULE, 0.5, 0.1) == 1
    db.commit()
    assert sent == ["discord"]
    by_name = {c["name"]: c for c in client.get("/v1/channels").json()["channels"]}
    assert by_name["S"]["last_status"] == "error" and "RuntimeError" in by_name["S"]["last_error"]
    assert "bug in the slack sender" not in by_name["S"]["last_error"]


def test_channels_are_contacted_in_parallel(client, org, db, monkeypatch):
    import time

    def slow(channel_type, config, message):
        time.sleep(0.4)

    monkeypatch.setattr(notifiers, "send", slow)
    for i in range(4):
        _create(client, "slack", {"webhook_url": SLACK}, f"s{i}")
    started = time.monotonic()
    assert dispatch_alert(db, org.id, RULE, 0.5, 0.1) == 4
    assert time.monotonic() - started < 1.2  # four sequential sends would take 1.6s


def test_firing_is_committed_before_any_network_call(client, org, db, monkeypatch):
    """A slow webhook must not keep a write transaction open (it would stall ingestion on SQLite)."""
    order = []
    real_commit = db.commit
    monkeypatch.setattr(db, "commit", lambda: (order.append("commit"), real_commit())[1])
    monkeypatch.setattr(notifiers, "send", lambda *a, **k: order.append("send"))
    _create(client, "slack", {"webhook_url": SLACK})
    for i in range(4):
        client.post("/v1/events", json={"trace_id": f"o{i}", "agent_id": "a", "status": "failed"})
    client.post(
        "/v1/alerts",
        json={
            "name": "e",
            "metric": "error_rate",
            "operator": "gt",
            "threshold": 0.1,
            "window_minutes": 60,
        },
    )
    order.clear()
    alert_service._last_realtime_eval.clear()
    alert_service.evaluate_alerts_for_org(str(org.id), db)
    assert "send" in order
    assert order.index("commit") < order.index("send")
