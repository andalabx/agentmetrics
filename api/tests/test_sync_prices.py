"""The script behind the daily price pull request: what it reports and when it changes the file."""

import importlib.util
import json
from pathlib import Path

import pytest
from app.core import price_data

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "sync_prices.py"
spec = importlib.util.spec_from_file_location("sync_prices", SCRIPT)
assert spec is not None and spec.loader is not None
sync = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync)

BUNDLED = json.loads(sync.BUNDLED.read_text(encoding="utf-8"))


def table(mutate=None):
    data = json.loads(json.dumps(BUNDLED))
    if mutate:
        mutate(data)
    return price_data.parse_dataset(json.dumps(data)), data


def test_no_change_is_reported_as_none():
    old, _ = table()
    new, _ = table()
    lines, changed = sync.describe(old, new)
    assert not changed
    assert lines == [f"Dataset `{old.version}` to `{new.version}`."]


def test_reports_new_removed_and_changed_models():
    old, _ = table()

    def change(data):
        data["models"] = [m for m in data["models"] if m["id"] != "gpt-6.2-sol"]
        next(m for m in data["models"] if m["id"] == "kimi-k2.6")["prices"][0]["input"] = 1.1
        data["models"].append(
            {"id": "new-model-1", "prices": [{"tier": "standard", "input": 1, "output": 2}]}
        )

    new, _ = table(change)
    text = "\n".join(sync.describe(old, new)[0])
    assert sync.describe(old, new)[1]
    assert "`new-model-1`" in text
    assert "No longer in the list (1)" in text and "`gpt-6.2-sol`" in text
    assert "`kimi-k2.6`: 0.95 / 4 to 1.1 / 4" in text


def test_a_big_move_is_called_out_first():
    old, _ = table()
    new, _ = table(
        lambda d: next(m for m in d["models"] if m["id"] == "gpt-6.2-sol")["prices"][0].update(
            input=50
        )
    )
    text = "\n".join(sync.describe(old, new)[0])
    assert "Check these first" in text
    assert text.index("Check these first") < text.index("Price changes")


def test_a_changed_source_alone_counts_as_a_change():
    old, _ = table()

    def change(data):
        record = next(m for m in data["models"] if m["id"] == "gpt-6.2-sol")
        record["prices"][0]["provenance"]["confidence"] = "cross_checked"

    new, _ = table(change)
    assert sync.describe(old, new)[1]


def test_main_leaves_the_file_alone_when_nothing_changed(tmp_path, monkeypatch, capsys):
    copy = tmp_path / "dataset.json"
    copy.write_bytes(sync.BUNDLED.read_bytes())
    monkeypatch.setattr(sync, "BUNDLED", copy)
    monkeypatch.setattr("sys.argv", ["sync_prices", "--file", str(copy)])
    before = copy.stat().st_mtime_ns
    assert sync.main() == 0
    assert copy.stat().st_mtime_ns == before
    assert "No change" in capsys.readouterr().out


def test_main_writes_the_file_and_summary_when_prices_changed(tmp_path, monkeypatch):
    bundled = tmp_path / "bundled.json"
    bundled.write_bytes(sync.BUNDLED.read_bytes())
    _, data = table(
        lambda d: next(m for m in d["models"] if m["id"] == "kimi-k2.6")["prices"][0].update(
            input=1.2
        )
    )
    new_file = tmp_path / "new.json"
    new_file.write_text(json.dumps(data), encoding="utf-8")
    summary = tmp_path / "summary.md"
    monkeypatch.setattr(sync, "BUNDLED", bundled)
    monkeypatch.setattr(
        "sys.argv", ["sync_prices", "--file", str(new_file), "--summary", str(summary)]
    )
    assert sync.main() == 0
    assert bundled.read_bytes() == new_file.read_bytes()
    assert "kimi-k2.6" in summary.read_text(encoding="utf-8")


def test_check_mode_changes_nothing(tmp_path, monkeypatch):
    bundled = tmp_path / "bundled.json"
    bundled.write_bytes(sync.BUNDLED.read_bytes())
    _, data = table(
        lambda d: next(m for m in d["models"] if m["id"] == "kimi-k2.6")["prices"][0].update(
            input=1.2
        )
    )
    new_file = tmp_path / "new.json"
    new_file.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(sync, "BUNDLED", bundled)
    monkeypatch.setattr("sys.argv", ["sync_prices", "--file", str(new_file), "--check"])
    original = bundled.read_bytes()
    assert sync.main() == 0
    assert bundled.read_bytes() == original


@pytest.mark.parametrize("raw", [b"junk", b"{}"])
def test_an_unusable_list_is_refused_and_nothing_is_written(tmp_path, monkeypatch, raw):
    bad = tmp_path / "bad.json"
    bad.write_bytes(raw)
    bundled = tmp_path / "bundled.json"
    original = sync.BUNDLED.read_bytes()
    bundled.write_bytes(original)
    monkeypatch.setattr(sync, "BUNDLED", bundled)
    monkeypatch.setattr("sys.argv", ["sync_prices", "--file", str(bad)])
    assert sync.main() == 1
    assert bundled.read_bytes() == original
