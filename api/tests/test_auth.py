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


def test_me_deleted_org_returns_401(client, db):
    from app.models.organization import Organization

    db.query(Organization).delete()
    db.commit()
    res = client.get("/v1/auth/me")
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


def test_key_banner_points_at_the_dashboard_that_is_actually_served(tmp_path, monkeypatch, capsys):
    import app.main as main
    from app.config import settings

    monkeypatch.setenv("AGENTMETRICS_KEY_FILE", "")
    static = tmp_path / "static"
    static.mkdir()

    monkeypatch.setattr(main, "_static_dir", static)
    main._print_key_banner("am_a")
    assert f"Dashboard : {settings.API_URL}" in capsys.readouterr().err

    monkeypatch.setattr(main, "_static_dir", tmp_path / "missing")
    main._print_key_banner("am_b")
    assert f"Dashboard : {settings.FRONTEND_URL}" in capsys.readouterr().err


def test_interactive_docs_and_schema_are_off_by_default(client):
    # Unknown paths return the dashboard's index page when it is bundled and a JSON 404 when it
    # is not, so check the content for the docs pages and the schema, not the status or type.
    for path in ("/docs", "/redoc", "/openapi.json"):
        body = client.get(path).text.lower()
        assert "swagger" not in body and "redoc" not in body, path
        assert "openapi" not in body and '"paths"' not in body, path


def test_dev_cors_origins_are_not_allowed_by_default(client):
    r = client.get("/health", headers={"Origin": "http://localhost:5173"})
    assert "access-control-allow-origin" not in r.headers


def test_api_responses_carry_security_headers(client):
    r = client.get("/health")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["content-security-policy"] == "default-src 'none'; frame-ancestors 'none'"
    # plain HTTP: HSTS would be ignored anyway
    assert "strict-transport-security" not in r.headers


def test_hsts_only_when_tls_reached_the_server(client):
    r = client.get("/health", headers={"X-Forwarded-Proto": "https"})
    assert r.headers["strict-transport-security"].startswith("max-age=")


def test_dashboard_pages_get_the_dashboard_csp(client):
    from app.main import app

    if not any(getattr(r, "path", "") == "/{full_path:path}" for r in app.routes):
        # the dashboard bundle is not built into this checkout
        return
    csp = client.get("/agents").headers["content-security-policy"]
    assert "script-src 'self'" in csp and "frame-ancestors 'none'" in csp
