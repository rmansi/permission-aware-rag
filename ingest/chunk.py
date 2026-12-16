"""Stage 2b: split tagged pages into small chunks, ready for embedding.
Run from the project root:  python ingest/chunk.py
"""
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

INPUT = Path("data/pages_tagged.jsonl")
OUTPUT = Path("data/chunks.jsonl")

MAX_CHARS = 1500  # upper limit per chunk, so it fits a 512-token embedding model
MIN_CHARS = 400   # shorter sections are joined with the next one

FENCE = re.compile(r"^\s*(```|~~~)")
HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")


def clean_line(line: str) -> str:
    """Remove website markup and keep the words."""
    line = re.sub(r"\{\{[<%].*?[%>]\}\}", "", line)        # Hugo tags like {{% alert %}}
    line = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", line)   # images: keep the description
    line = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", line)    # links: keep the text
    line = re.sub(r"\s*\{#[^}]*\}", "", line)               # heading anchors like {#my-id}
    return line.rstrip()


def split_long(text: str) -> list[str]:
    """Cut text that is over the limit: at line breaks first, then between words."""
    if len(text) <= MAX_CHARS:
        return [text]
    pieces, current = [], ""
    for line in text.split("\n"):
        while len(line) > MAX_CHARS:
            cut = line.rfind(" ", 1, MAX_CHARS + 1)
            cut = cut if cut > 0 else MAX_CHARS
            if current:
                pieces.append(current)
                current = ""
            pieces.append(line[:cut])
            line = line[cut:].lstrip()
        if current and len(current) + 1 + len(line) > MAX_CHARS:
            pieces.append(current)
            current = line
        else:
            current = f"{current}\n{line}" if current else line
    if current:
        pieces.append(current)
    return pieces


def read_blocks(text: str):
    """Yield (heading_path, is_heading, block) for each heading, paragraph and code block."""
    text = re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)
    headings: list[tuple[int, str]] = []
    lines: list[str] = []
    fence = None

    def path() -> str:
        return " > ".join(name for _, name in headings)

    for raw in text.splitlines():
        marker = FENCE.match(raw)
        if marker and fence in (None, marker.group(1)):
            fence = None if fence else marker.group(1)
            lines.append(raw.rstrip())
            continue
        if fence:  # inside a code block: '#' is a comment, not a heading
            lines.append(raw.rstrip())
            continue
        line = clean_line(raw)
        heading = HEADING.match(line)
        if (heading or not line.strip()) and lines:
            yield path(), False, "\n".join(lines)
            lines = []
        if heading:
            level, name = len(heading.group(1)), heading.group(2)
            headings = [h for h in headings if h[0] < level] + [(level, name)]
            yield path(), True, line
        elif line.strip():
            lines.append(line)
    if lines:
        yield path(), False, "\n".join(lines)


def split_page(text: str) -> list[tuple[str, str]]:
    """Return a list of (heading_path, chunk_text) for one page."""
    chunks, parts, start, has_body = [], [], "", False

    def size() -> int:
        return sum(len(p) + 2 for p in parts)

    def flush() -> None:
        nonlocal parts, has_body
        if has_body:  # a heading with nothing under it is not worth searching
            chunks.append((start, "\n\n".join(parts)))
        parts, has_body = [], False

    for heading, is_heading, block in read_blocks(text):
        if is_heading and size() >= MIN_CHARS:
            flush()
        for piece in split_long(block):
            if parts and size() + len(piece) > MAX_CHARS:
                flush()
            if not parts:
                start = heading
            parts.append(piece)
            has_body = has_body or not is_heading
    flush()
    return chunks


def is_placeholder(text: str) -> bool:
    return len(text) < 400 and "placeholder page" in text.lower()


def main() -> None:
    if not INPUT.exists():
        raise SystemExit(f"Can't find {INPUT}. Run python ingest/tag.py first.")

    with INPUT.open(encoding="utf-8") as f:
        pages = [json.loads(line) for line in f]

    levels, sizes, seen_ids = Counter(), [], set()
    placeholders = empty = 0
    with OUTPUT.open("w", encoding="utf-8") as out:
        for page in pages:
            if is_placeholder(page["text"]):
                placeholders += 1
                continue
            chunks = split_page(page["text"])
            if not chunks:
                empty += 1
                continue
            repeats = Counter()
            for heading, text in chunks:
                # The ID uses the page and heading, not the position on the page,
                # so editing one section doesn't rename every chunk after it.
                key = f"{page['path']}|{heading}|{repeats[heading]}"
                repeats[heading] += 1
                chunk_id = hashlib.sha256(key.encode("utf-8")).hexdigest()[:20]
                if chunk_id in seen_ids:
                    raise SystemExit(f"Duplicate chunk ID for {key}")
                seen_ids.add(chunk_id)
                record = {
                    "chunk_id": chunk_id,
                    "path": page["path"],
                    "url": page["url"],
                    "title": page["title"],
                    "heading": heading,
                    "access_level": page["access_level"],
                    "text": text,
                    "content_hash": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                    "source_commit": page["source_commit"],
                }
                out.write(json.dumps(record, ensure_ascii=False) + "\n")
                levels[page["access_level"]] += 1
                sizes.append(len(text))

    sizes.sort()
    print(f"Saved {len(sizes)} chunks to {OUTPUT}")
    print(f"Skipped {placeholders} placeholder pages and {empty} pages with no text")
    print(f"Chunk length in characters: median {sizes[len(sizes) // 2]}, longest {sizes[-1]}")
    for level in ("public", "employee", "manager"):
        print(f"{level:10}{levels[level]:>8} chunks")


if __name__ == "__main__":
    main()
