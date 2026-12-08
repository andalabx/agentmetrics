# Copy the product docs into the server so search_docs works where the Docker image cannot see docs/.
# Run after changing a page in docs/: `python api/scripts/sync_mcp_docs.py` (a test fails on drift).

import shutil
from pathlib import Path

root = Path(__file__).resolve().parents[2]
target = Path(__file__).resolve().parents[1] / "app" / "mcp_server" / "docs"
if target.exists():
    shutil.rmtree(target)
(target / "integrations").mkdir(parents=True)
for source in sorted((root / "docs").glob("*.md")):
    shutil.copy(source, target / source.name)
for source in sorted((root / "docs" / "integrations").glob("*.md")):
    shutil.copy(source, target / "integrations" / source.name)
print(f"copied {len(list(target.rglob('*.md')))} pages to {target}")
