"""Data quality checks the Airflow pipeline runs between steps.

Plain functions with no Airflow import, so they can be tested and reused on
their own. Each returns a list of problems; an empty list means the check passed.
"""
import json
from pathlib import Path

from common import EMBED_DIM, LEVELS
from ingest import chunk, load, tag

REQUIRED = ["chunk_id", "path", "url", "title", "access_level", "text", "content_hash", "source_commit"]


def read_jsonl(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f]


def check_chunks_file(path: Path = chunk.OUTPUT) -> tuple[list[str], dict]:
    """Checks chunks.jsonl before anything is written to the database."""
    if not path.exists():
        return [f"{path} is missing"], {}
    rows = read_jsonl(path)
    problems = []
    if not rows:
        problems.append("no chunks at all")

    missing = [r.get("chunk_id", "?") for r in rows if any(not r.get(k) for k in REQUIRED)]
    if missing:
        problems.append(f"{len(missing)} chunks have an empty required field, e.g. {missing[:3]}")

    ids = [r["chunk_id"] for r in rows]
    if len(ids) != len(set(ids)):
        problems.append(f"{len(ids) - len(set(ids))} duplicate chunk IDs")

    bad_level = [r["path"] for r in rows if r["access_level"] not in LEVELS]
    if bad_level:
        problems.append(f"{len(bad_level)} chunks have an unknown access level, e.g. {bad_level[:3]}")

    # The stored level must be what the rules say today, so a stale file can't leak a page.
    drift = sorted({r["path"] for r in rows if r["access_level"] != tag.rule_level(r["path"])})
    if drift:
        problems.append(f"{len(drift)} pages carry a level the rules don't give them, e.g. {drift[:3]}")

    too_long = [r["chunk_id"] for r in rows if len(r["text"]) > chunk.MAX_CHARS]
    if too_long:
        problems.append(f"{len(too_long)} chunks are longer than {chunk.MAX_CHARS} characters")

    commits = {r["source_commit"] for r in rows}
    if len(commits) > 1:
        problems.append(f"chunks come from {len(commits)} different handbook versions")

    stats = {"chunks": len(rows), "pages": len({r["path"] for r in rows})}
    for level in LEVELS:
        stats[level] = sum(r["access_level"] == level for r in rows)
    return problems, stats


def needs_load(conn) -> dict:
    """Compare chunks.jsonl with the database: what would the load step change?"""
    wanted = {cid: (c["embed_hash"], c["access_level"], c["url"]) for cid, c in load.read_chunks().items()}
    stored = {
        cid: (h, lvl, url)
        for cid, h, lvl, url in conn.execute("SELECT chunk_id, embed_hash, access_level, url FROM chunks").fetchall()
    }
    return {
        "to_embed": sum(cid not in stored or stored[cid][0] != w[0] for cid, w in wanted.items()),
        "to_remove": sum(cid not in wanted for cid in stored),
        "to_relabel": sum(cid in stored and stored[cid][0] == w[0] and stored[cid][1:] != w[1:]
                          for cid, w in wanted.items()),
    }


def check_database(conn, path: Path = chunk.OUTPUT) -> tuple[list[str], dict]:
    """Checks the database after loading: it should match chunks.jsonl exactly."""
    problems = []
    expected = {r["chunk_id"]: r["access_level"] for r in read_jsonl(path)}
    stored = dict(conn.execute("SELECT chunk_id, access_level FROM chunks").fetchall())
    if stored.keys() != expected.keys():
        problems.append(
            f"database has {len(stored.keys() - expected.keys())} extra and "
            f"{len(expected.keys() - stored.keys())} missing chunks compared with chunks.jsonl"
        )
    wrong = [cid for cid, level in stored.items() if cid in expected and expected[cid] != level]
    if wrong:
        problems.append(f"{len(wrong)} chunks are stored with a different access level than chunks.jsonl")

    nulls = conn.execute("SELECT count(*) FROM chunks WHERE embedding IS NULL").fetchone()[0]
    if nulls:
        problems.append(f"{nulls} chunks have no embedding")
    dims = {d for (d,) in conn.execute("SELECT DISTINCT vector_dims(embedding) FROM chunks").fetchall()}
    if dims - {EMBED_DIM}:
        problems.append(f"embeddings with the wrong size: {sorted(dims)} (expected {EMBED_DIM})")

    return problems, {"stored_chunks": len(stored), "missing_embeddings": nulls}
