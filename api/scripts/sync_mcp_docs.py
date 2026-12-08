# Copy the product docs into the server so search_docs works everywhere it runs.
#
# The Docker image is built from api/ alone, so it cannot see the repository's docs folder. The
# copies live in app/mcp_server/docs, and a test fails when they drift from docs/.
#
# Run after changing a page in docs/: `python api/scripts/sync_mcp_docs.py`.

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
