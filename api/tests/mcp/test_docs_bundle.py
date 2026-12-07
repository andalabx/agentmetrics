# The docs search answers from copies of docs/ kept inside the server, because the Docker image is
# built from api/ alone. This fails when a page changed and the copies were not refreshed.

from pathlib import Path

import pytest

BUNDLED = Path(__file__).resolve().parents[2] / "app" / "mcp_server" / "docs"
REPO = Path(__file__).resolve().parents[3] / "docs"


@pytest.mark.skipif(not REPO.is_dir(), reason="the repository docs are not here")
def test_the_bundled_docs_match_the_repository_docs():
    expected = {p.relative_to(REPO).as_posix(): p.read_bytes() for p in REPO.rglob("*.md")}
    found = {p.relative_to(BUNDLED).as_posix(): p.read_bytes() for p in BUNDLED.rglob("*.md")}
    assert set(found) == set(expected), "run: python api/scripts/sync_mcp_docs.py"
    stale = [
        n
        for n in expected
        if expected[n].replace(b"\r\n", b"\n") != found[n].replace(b"\r\n", b"\n")
    ]
    assert not stale, f"out of date: {stale}. Run: python api/scripts/sync_mcp_docs.py"
