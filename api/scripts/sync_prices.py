# Refresh the price list bundled with the server from ModelPrices, and say what changed.
#
#   python api/scripts/sync_prices.py                 download the live list
#   python api/scripts/sync_prices.py --file x.json   use a file you already have
#   python api/scripts/sync_prices.py --check         report only, change nothing
#
# The list is validated first (see app/core/price_data.py). The bundled file is rewritten only
# when a price, a model or a source changed, so a daily run that finds nothing new leaves no diff.
# --summary FILE writes the changes as Markdown, for a pull request. Exit status: 0 when done
# (changed or not), 1 when the list is unusable.

import argparse
import sys
import urllib.request
from pathlib import Path

API = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(API))

from app.core.price_data import MAX_BYTES, PriceDataError, Table, load_file, parse_dataset  # noqa: E402

BUNDLED = API / "app" / "price_list" / "dataset.json"
DEFAULT_URL = "https://modelprices.andalabx.com/data/dataset.json"
BIG_MOVE = 10.0


def fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "price-refresh/1.0"})
    with urllib.request.urlopen(request, timeout=30) as response:
        data: bytes = response.read(MAX_BYTES + 1)
    return data


def describe(old: Table, new: Table) -> tuple[list[str], bool]:
    lines: list[str] = []
    added = sorted(set(new.prices) - set(old.prices))
    removed = sorted(set(old.prices) - set(new.prices))
    moved = []
    for model_id in sorted(set(old.prices) & set(new.prices)):
        before, after = old.prices[model_id], new.prices[model_id]
        if before != after:
            moved.append((model_id, before, after))
    sources = sorted(
        m
        for m in set(old.prices) & set(new.prices)
        if old.provenance.get(m) != new.provenance.get(m)
    )
    big = []
    for model_id, before, after in moved:
        for key in ("input", "output"):
            a, b = before.get(key, 0.0), after.get(key, 0.0)
            if a != b and (a == 0 or b == 0 or not 1 / BIG_MOVE <= b / a <= BIG_MOVE):
                big.append(model_id)
                break
    lines.append(f"Dataset `{old.version}` to `{new.version}`.")
    if big:
        lines += [
            "",
            "**Check these first: the price moved more than 10 times, or to or from zero.**",
        ]
        lines += [f"- `{m}`" for m in sorted(set(big))]
    if added:
        lines += ["", f"New models ({len(added)}):"] + [f"- `{m}`" for m in added]
    if removed:
        lines += ["", f"No longer in the list ({len(removed)}):"] + [f"- `{m}`" for m in removed]
    if moved:
        lines += ["", f"Price changes ({len(moved)}):"]
        for model_id, before, after in moved:
            was = f"{before['input']:g} / {before['output']:g}"
            now = f"{after['input']:g} / {after['output']:g}"
            lines.append(f"- `{model_id}`: {was} to {now} (input / output, USD per million tokens)")
    if sources:
        lines += ["", f"Source or confidence changed for {len(sources)} model(s)."]
    changed = bool(added or removed or moved or sources)
    return lines, changed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--file", type=Path)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--summary", type=Path)
    args = parser.parse_args()

    try:
        raw = args.file.read_bytes() if args.file else fetch(args.url)
        new = parse_dataset(raw)
    except (PriceDataError, OSError) as exc:
        print(f"unusable price list: {exc}", file=sys.stderr)
        return 1
    lines, changed = describe(load_file(BUNDLED), new)
    print("\n".join(lines))
    if not changed:
        print("No change to the bundled list.")
        return 0
    if args.summary:
        args.summary.write_text("\n".join(lines) + "\n", encoding="utf-8")
    if not args.check:
        BUNDLED.write_bytes(raw)
        print(f"Wrote {BUNDLED}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
