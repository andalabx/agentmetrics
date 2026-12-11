from __future__ import annotations

import re
from pathlib import Path

import pytest

from agentmetrics_shared.pricing import MODEL_PRICING

ROOT = Path(__file__).resolve().parents[4]
TS_FILE = ROOT / "packages/shared/typescript/src/pricing.ts"
# The server does not share this table: it prices from the ModelPrices list it downloads, and the
# cost it works out replaces the estimate an SDK sends. Only the two SDK copies are kept equal.
needs_checkout = pytest.mark.skipif(
    not TS_FILE.exists(), reason="the TypeScript package is not in this checkout"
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
