"""Stage 1: collect every handbook page into data/pages.jsonl.
Run from the project root:  python ingest/collect.py
"""
import hashlib
import json
import re
import subprocess
from pathlib import Path

HANDBOOK_REPO = Path("data/handbook")
CONTENT_DIR = HANDBOOK_REPO / "content" / "handbook"
OUTPUT = Path("data/pages.jsonl")


def split_front_matter(raw: str) -> tuple[dict, str]:
    """Return (metadata, body). Handbook pages start with a '---' YAML block."""
    meta = {}
    if raw.startswith("---"):
        parts = raw.split("---", 2)
        if len(parts) == 3:
            for line in parts[1].splitlines():
                m = re.match(r"^([A-Za-z_]+):\s*(.+)$", line)
                if m:
                    meta[m.group(1)] = m.group(2).strip().strip("'\"")
            raw = parts[2]
    return meta, raw.strip()


def guess_title(meta: dict, body: str, path: Path) -> str:
    if meta.get("title"):
        return meta["title"]
    heading = re.search(r"^#{1,3}\s+(.+)$", body, re.MULTILINE)
    if heading:
        return heading.group(1).strip()
    return path.stem.replace("-", " ").title()


def page_url(path: Path) -> str:
    """content/handbook/about/_index.md -> /handbook/about/"""
    rel = path.relative_to(CONTENT_DIR).with_suffix("")
    parts = [p for p in rel.parts if p not in ("_index", "index")]
    return "/handbook/" + "/".join(parts) + ("/" if parts else "")


def current_commit() -> str:
    try:
        return subprocess.run(
            ["git", "-C", str(HANDBOOK_REPO), "rev-parse", "HEAD"],
            capture_output=True, text=True, check=True,
        ).stdout.strip()
    except Exception:
        return "unknown"


def main() -> None:
    if not CONTENT_DIR.exists():
        raise SystemExit(f"Can't find {CONTENT_DIR}. Did you clone the handbook into data/handbook?")

    commit = current_commit()
    count, skipped = 0, 0
    with OUTPUT.open("w", encoding="utf-8") as out:
        for path in sorted(CONTENT_DIR.rglob("*.md")):
            raw = path.read_text(encoding="utf-8", errors="ignore")
            meta, body = split_front_matter(raw)
            if len(body) < 50:  # skip near-empty pages
                skipped += 1
                continue
            rel_parts = path.relative_to(CONTENT_DIR).parts
            record = {
                "path": str(path.relative_to(HANDBOOK_REPO)).replace("\\", "/"),
                "url": page_url(path),
                "title": guess_title(meta, body, path),
                "section": rel_parts[0] if len(rel_parts) > 1 else "root",
                "text": body,
                "content_hash": hashlib.sha256(body.encode("utf-8")).hexdigest(),
                "source_commit": commit,
            }
            out.write(json.dumps(record, ensure_ascii=False) + "\n")
            count += 1

    print(f"Saved {count} pages to {OUTPUT} (skipped {skipped} near-empty pages)")


if __name__ == "__main__":
    main()