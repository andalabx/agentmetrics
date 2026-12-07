# The product docs, bundled with the package so answers match the installed version and work
# without a network. In a source checkout it reads the repository's docs folder instead.

import re
from pathlib import Path
from typing import Any

_HEADING = re.compile(r"^(#{1,3})\s+(.*)$")
_WORDS = re.compile(r"[a-z0-9_]+")
_STOP = frozenset(
    "a an and are as at be but by do does for from how i in is it my of on or the to what when "
    "where which why with you your".split()
)
MAX_PASSAGE = 700


def _find_root() -> Path | None:
    bundled = Path(__file__).parent / "docs"
    if bundled.is_dir() and any(bundled.rglob("*.md")):
        return bundled
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "docs"
        if (candidate / "alerts.md").is_file():
            return candidate
    return None


def _terms(text: str) -> list[str]:
    return [w for w in _WORDS.findall(text.lower()) if w not in _STOP and len(w) > 1]


class DocsStore:
    def __init__(self, root: Path | None = None) -> None:
        self.root = root if root is not None else _find_root()
        self._pages: dict[str, str] = {}
        if self.root is not None:
            for path in sorted(self.root.rglob("*.md")):
                name = path.relative_to(self.root).with_suffix("").as_posix()
                self._pages[name] = path.read_text(encoding="utf-8")
        self._sections = [s for name, text in self._pages.items() for s in self._split(name, text)]

    @staticmethod
    def _split(name: str, text: str) -> list[dict[str, str]]:
        sections: list[dict[str, str]] = []
        title, in_code = name, False
        lines: list[str] = []
        for line in text.splitlines():
            if line.strip().startswith("```"):
                in_code = not in_code
            match = None if in_code else _HEADING.match(line)
            if match:
                if "".join(lines).strip():
                    sections.append(
                        {"page": name, "heading": title, "text": "\n".join(lines).strip()}
                    )
                title, lines = match.group(2).strip(), []
            else:
                lines.append(line)
        if "".join(lines).strip():
            sections.append({"page": name, "heading": title, "text": "\n".join(lines).strip()})
        return sections

    def names(self) -> list[str]:
        return list(self._pages)

    def get(self, name: str) -> str | None:
        return self._pages.get(name.strip().strip("/").removesuffix(".md"))

    def title(self, name: str) -> str:
        first = (self._pages.get(name) or "").splitlines()[:1]
        return first[0].lstrip("# ").strip() if first else name

    def search(self, query: str, limit: int = 5) -> list[dict[str, Any]]:
        terms = _terms(query)
        if not terms:
            return []
        scored: list[tuple[float, dict[str, str]]] = []
        for section in self._sections:
            heading = section["heading"].lower()
            body = section["text"].lower()
            score = 0.0
            for term in terms:
                score += 3 * heading.count(term) + min(body.count(term), 5)
            hits = sum(1 for t in terms if t in heading or t in body)
            if score and hits:
                scored.append((score * (hits / len(terms)), section))
        scored.sort(key=lambda item: -item[0])
        results: list[dict[str, Any]] = []
        for score, section in scored[:limit]:
            passage = section["text"]
            if len(passage) > MAX_PASSAGE:
                first = min(
                    (passage.lower().find(t) for t in terms if t in passage.lower()), default=0
                )
                start = max(0, first - 120)
                passage = ("…" if start else "") + passage[start : start + MAX_PASSAGE] + "…"
            results.append(
                {
                    "page": section["page"],
                    "section": section["heading"],
                    "passage": passage,
                    "score": round(score, 2),
                }
            )
        return results
