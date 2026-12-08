from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path
from typing import Any

import pytest

from agentmetrics_shared.pricing import MODEL_PRICING

ROOT = Path(__file__).resolve().parents[4]
TS_FILE = ROOT / "packages/shared/typescript/src/pricing.ts"
SERVER_FILE = ROOT / "api/app/core/pricing.py"
needs_checkout = pytest.mark.skipif(
    not (TS_FILE.exists() and SERVER_FILE.exists()),
    reason="the server and the TypeScript package are not in this checkout",
)
# The server is written for newer Python than this package supports, so its module cannot load on 3.9.
needs_server_python = pytest.mark.skipif(
    sys.version_info < (3, 10), reason="the server needs Python 3.10 or newer"
)


def _typescript_table() -> dict[str, tuple[float, float, float | None, float | None]]:
    text = TS_FILE.read_text(encoding="utf-8")
    body = text.split("export const MODEL_PRICING", 1)[1].split("\n};", 1)[0]
    table = {}
    for key, values in re.findall(r'^\s+"?([^"\s:]+)"?:\s*\[([^\]]*)\],?$', body, re.M):
        parts = [None if v.strip() == "undefined" else float(v) for v in values.split(",")]
        parts += [None] * (4 - len(parts))
        table[key] = (parts[0] or 0.0, parts[1] or 0.0, parts[2], parts[3])
    return table


def _server_table() -> dict[str, dict[str, float]]:
    # The server's pricing module imports nothing from the server, so it loads on its own.
    spec = importlib.util.spec_from_file_location("server_pricing", SERVER_FILE)
    assert spec is not None and spec.loader is not None
    module: Any = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return dict(module.MODEL_PRICES)


@needs_checkout
def test_the_typescript_table_is_the_python_one():
    typescript = _typescript_table()
    assert len(typescript) > 100
    assert set(typescript) == set(MODEL_PRICING)
    wrong = {
        k: (MODEL_PRICING[k], typescript[k])
        for k in typescript
        if typescript[k] != MODEL_PRICING[k]
    }
    assert wrong == {}


@needs_checkout
@needs_server_python
def test_the_server_agrees_with_this_table_on_every_model_they_share():
    server = _server_table()
    disagree = {}
    for key, ours in MODEL_PRICING.items():
        entry = server.get(key)
        if entry is None:
            continue
        theirs = (
            entry["input"],
            entry["output"],
            entry.get("cache_read"),
            entry.get("cache_write"),
        )
        pairs = [(a, b) for a, b in zip(ours, theirs) if a is not None and b is not None]
        if len(pairs) < 2 or any(abs(a - b) > 1e-9 for a, b in pairs):
            disagree[key] = (ours, theirs)
    assert disagree == {}


@needs_checkout
@needs_server_python
def test_the_server_prices_are_plausible_numbers():
    for key, entry in _server_table().items():
        assert all(v >= 0 for v in entry.values()), key
