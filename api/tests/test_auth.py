def test_me_returns_org(client):
    res = client.get("/v1/auth/me")
    assert res.status_code == 200
    data = res.json()
    assert data["email"] == "test@example.com"
    assert data["company_name"] == "Test Co"


def test_update_company_name(client):
    res = client.patch("/v1/auth/me", json={"company_name": "Updated Co"})
    assert res.status_code == 200
    assert res.json()["company_name"] == "Updated Co"


def test_update_slack_webhook(client):
    webhook = "https://hooks.slack.com/services/T00/B00/xxx"
    res = client.patch("/v1/auth/me", json={"slack_webhook": webhook})
    assert res.status_code == 200
    assert res.json()["slack_webhook"] == webhook


def test_me_deleted_org_returns_401(client, db):
    from app.models.organization import Organization

    db.query(Organization).delete()
    db.commit()
    res = client.get("/v1/auth/me")
    # After org is deleted the key hash no longer matches any org → 401
    assert res.status_code == 401


def test_key_banner_honors_key_file_override(tmp_path, monkeypatch, capsys):
    from app.main import _print_key_banner

    target = tmp_path / "nested" / "initial_api_key"
    monkeypatch.setenv("AGENTMETRICS_KEY_FILE", str(target))
    _print_key_banner("am_test_value")
    assert target.read_text().strip() == "am_test_value"

    monkeypatch.setenv("AGENTMETRICS_KEY_FILE", "")
    other = tmp_path / "should_not_exist"
    _print_key_banner("am_other")
    assert not other.exists()
    assert "Save this key" in capsys.readouterr().err


def test_interactive_docs_and_schema_are_off_by_default(client):
    # When the dashboard is bundled, unknown paths return its index page, so check the content,
    # not just the status code.
    for path in ("/docs", "/redoc", "/openapi.json"):
        r = client.get(path)
        assert "swagger" not in r.text.lower() and "redoc" not in r.text.lower(), path
        assert not r.headers.get("content-type", "").startswith("application/json"), path


def test_dev_cors_origins_are_not_allowed_by_default(client):
    r = client.get("/health", headers={"Origin": "http://localhost:5173"})
    assert "access-control-allow-origin" not in r.headers


def test_api_responses_carry_security_headers(client):
    r = client.get("/health")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["content-security-policy"] == "default-src 'none'; frame-ancestors 'none'"
    assert "strict-transport-security" not in r.headers  # plain HTTP: HSTS would be ignored anyway


def test_hsts_only_when_tls_reached_the_server(client):
    r = client.get("/health", headers={"X-Forwarded-Proto": "https"})
    assert r.headers["strict-transport-security"].startswith("max-age=")


def test_dashboard_pages_get_the_dashboard_csp(client):
    from app.main import app

    if not any(getattr(r, "path", "") == "/{full_path:path}" for r in app.routes):
        return  # the dashboard bundle is not built into this checkout
    csp = client.get("/agents").headers["content-security-policy"]
    assert "script-src 'self'" in csp and "frame-ancestors 'none'" in csp
