"""Copy the product docs into the package so search_docs works offline.

Run before building a wheel: `python scripts/bundle_docs.py`.
"""

import shutil
from pathlib import Path

root = Path(__file__).resolve().parents[3]
target = Path(__file__).resolve().parents[1] / "agentmetrics_mcp" / "docs"
if target.exists():
    shutil.rmtree(target)
(target / "integrations").mkdir(parents=True)
for source in sorted((root / "docs").glob("*.md")):
    shutil.copy(source, target / source.name)
for source in sorted((root / "docs" / "integrations").glob("*.md")):
    shutil.copy(source, target / "integrations" / source.name)
print(f"copied {len(list(target.rglob('*.md')))} pages to {target}")
