"""Serving the bundled dashboard: real files as themselves, client routes as index.html."""

import pytest
from app.dashboard import mount_dashboard
from fastapi import FastAPI
from fastapi.testclient import TestClient


@pytest.fixture
def site(tmp_path):
    root = tmp_path / "static"
    (root / "assets").mkdir(parents=True)
    (root / "logos").mkdir()
    (root / "index.html").write_text("<html>INDEX</html>")
    (root / "favicon.svg").write_text("<svg>ICON</svg>")
    (root / "site.webmanifest").write_text('{"name": "am"}')
    (root / "logos" / "anthropic.svg").write_text("<svg>LOGO</svg>")
    (root / "assets" / "app.js").write_text("console.log(1)")
    (tmp_path / "secret.txt").write_text("TOP SECRET")

    app = FastAPI()

    @app.get("/health")
    def health():
        return {"status": "ok"}

    mount_dashboard(app, root)
    return TestClient(app)


def test_real_files_are_served_as_themselves(site):
    icon = site.get("/favicon.svg")
    assert icon.text == "<svg>ICON</svg>" and "svg" in icon.headers["content-type"]
    assert site.get("/site.webmanifest").json() == {"name": "am"}
    assert site.get("/logos/anthropic.svg").text == "<svg>LOGO</svg>"
    assert site.get("/assets/app.js").text == "console.log(1)"


def test_client_side_routes_get_the_index_page(site):
    for path in ("/", "/dashboard", "/agents/some-agent", "/runs/abc-123"):
        assert site.get(path).text == "<html>INDEX</html>", path


def test_existing_api_routes_still_win(site):
    assert site.get("/health").json() == {"status": "ok"}


def test_unknown_api_paths_are_a_json_404_not_the_page(site):
    for path in ("/v1/nope", "/v1/agents/does/not/exist", "/v1"):
        r = site.get(path)
        assert r.status_code == 404 and r.json() == {"detail": "Not found"}, path


@pytest.mark.parametrize(
    "path", ["/../secret.txt", "/..%2fsecret.txt", "/%2e%2e/secret.txt", "/logos/../../secret.txt"]
)
def test_paths_cannot_escape_the_dashboard_folder(site, path):
    r = site.get(path)
    assert "TOP SECRET" not in r.text
    assert r.text == "<html>INDEX</html>"
