"""Stage 2c: embed the chunks and store them in Postgres.
Run from the project root:  python -m ingest.load

Safe to stop and run again: it only embeds chunks that are new or changed.
"""
import hashlib
import json
import time
from pathlib import Path

from common import EMBED_DIM, EMBED_MODEL, LEVELS, connect, load_model

INPUT = Path("data/chunks.jsonl")
BATCH = 256  # chunks saved to the database at a time
MAX_REMOVED = 0.2  # stop if more than this share would disappear at once

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS chunks (
    chunk_id      text PRIMARY KEY,
    path          text NOT NULL,
    url           text NOT NULL,
    title         text NOT NULL,
    heading       text NOT NULL,
    access_level  text NOT NULL CHECK (access_level IN ({", ".join(f"'{x}'" for x in LEVELS)})),
    text          text NOT NULL,
    content_hash  text NOT NULL,
    source_commit text NOT NULL,  -- the handbook version this text was last changed from
    embed_hash    text NOT NULL,
    embedding     vector({EMBED_DIM}) NOT NULL,
    updated_at    timestamptz NOT NULL DEFAULT now()
)
"""

# Postgres keeps this column up to date by itself whenever a chunk changes.
# A, B and D mark titles, headings and body text, so search can weigh them.
KEYWORDS = """
ALTER TABLE chunks ADD COLUMN IF NOT EXISTS keywords tsvector GENERATED ALWAYS AS (
    setweight(to_tsvector('english', title), 'A') ||
    setweight(to_tsvector('english', heading), 'B') ||
    setweight(to_tsvector('english', text), 'D')
) STORED
"""

# The second lock. rag_reader can only see rows at or below the level named in
# app.role. If app.role isn't set, or isn't a real level, it sees nothing.
LOCKED = ["chunks", "words"]  # every table that holds handbook text
ORDER = "ARRAY[" + ", ".join(f"'{x}'" for x in LEVELS) + "]"
LOCK_ROLE = """
DO $$ BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'rag_reader') THEN
        CREATE ROLE rag_reader NOLOGIN;
    END IF;
END $$;
GRANT rag_reader TO CURRENT_USER;
"""
LOCK_TABLE = f"""
GRANT SELECT ON {{table}} TO rag_reader;
ALTER TABLE {{table}} ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS by_role ON {{table}};
CREATE POLICY by_role ON {{table}} FOR SELECT TO rag_reader USING (
    array_position({ORDER}, access_level)
    <= (SELECT array_position({ORDER}, current_setting('app.role', true)))
);
"""

# How many chunks each word appears in, for spelling correction.
WORDS = """
CREATE TABLE IF NOT EXISTS words (
    word          text NOT NULL,
    access_level  text NOT NULL,
    chunks        integer NOT NULL,
    PRIMARY KEY (word, access_level)
)
"""

# One row for each finished update, so we can tell how fresh a database is.
UPDATES = """
CREATE TABLE IF NOT EXISTS updates (
    finished_at   timestamptz PRIMARY KEY DEFAULT now(),
    source_commit text NOT NULL,
    removed       integer NOT NULL,
    embedded      integer NOT NULL,
    total         integer NOT NULL
)
"""

COLUMNS = ["chunk_id", "path", "url", "title", "heading", "access_level",
           "text", "content_hash", "source_commit", "embed_hash"]


def prepare_database(conn) -> None:
    """Create or update the table, the keyword index and the second lock."""
    conn.execute(SCHEMA)
    conn.execute(KEYWORDS)
    conn.execute("CREATE INDEX IF NOT EXISTS chunks_keywords ON chunks USING gin (keywords)")
    conn.execute("CREATE EXTENSION IF NOT EXISTS fuzzystrmatch")
    conn.execute(WORDS)
    conn.execute(UPDATES)
    conn.execute(LOCK_ROLE)
    for table in LOCKED:
        conn.execute(LOCK_TABLE.format(table=table))
    conn.commit()


def count_words(conn) -> None:
    """Fill the words table again from the stored chunks."""
    conn.execute("DELETE FROM words")
    for level in LEVELS:
        conn.execute(f"""
            INSERT INTO words
            SELECT word, '{level}', ndoc FROM ts_stat($$
                SELECT to_tsvector('simple', title || ' ' || heading || ' ' || text)
                FROM chunks WHERE access_level = '{level}'
            $$) WHERE word ~ '^[a-z]{{4,}}$'
        """)
    conn.commit()


def embed_text(chunk: dict) -> str:
    """What the model reads: the title and heading give a short chunk its context."""
    return f"{chunk['title']}\n{chunk['heading']}\n\n{chunk['text']}"


def read_chunks() -> dict[str, dict]:
    if not INPUT.exists():
        raise SystemExit(f"Can't find {INPUT}. Run python ingest/chunk.py first.")
    chunks = {}
    with INPUT.open(encoding="utf-8") as f:
        for line in f:
            # Postgres text can't store the NUL character.
            chunk = {key: value.replace("\x00", "") for key, value in json.loads(line).items()}
            chunk["embed_hash"] = hashlib.sha256(
                f"{EMBED_MODEL}\n{embed_text(chunk)}".encode("utf-8")
            ).hexdigest()
            chunks[chunk["chunk_id"]] = chunk
    if not chunks:
        raise SystemExit(f"{INPUT} is empty, so nothing was changed in the database.")
    return chunks


def check_removal(missing: int, stored: int, what: str) -> None:
    """A broken download looks just like a mass deletion, so stop and ask."""
    if stored and missing / stored > MAX_REMOVED:
        raise SystemExit(
            f"Stopped: {missing} of {stored} stored {what} are missing from the new data. Nothing was removed.\n"
            "If that is really what you want, raise MAX_REMOVED in ingest/load.py and run this again."
        )


def remove_deleted_pages(conn, paths: set[str]) -> int:
    """Remove every stored page that isn't in `paths`. Returns how many were removed."""
    stored = {path for (path,) in conn.execute("SELECT DISTINCT path FROM chunks").fetchall()}
    gone = stored - paths
    check_removal(len(gone), len(stored), "pages")
    conn.execute("DELETE FROM chunks WHERE path = ANY(%s)", (list(gone),))
    conn.commit()
    return len(gone)


def sync_existing(conn, chunks: dict[str, dict]) -> tuple[set[str], int]:
    """Remove outdated rows and refresh access levels.
    Returns the IDs still up to date, and how many rows were removed.

    This runs before the slow embedding step, so a deleted page or a tightened
    access level takes effect straight away.
    """
    stored = conn.execute("SELECT chunk_id, embed_hash, access_level, url FROM chunks").fetchall()
    check_removal(sum(row[0] not in chunks for row in stored), len(stored), "chunks")
    outdated, changed, current = [], [], set()
    for chunk_id, embed_hash, *details in stored:
        new = chunks.get(chunk_id)
        if new is None or new["embed_hash"] != embed_hash:
            outdated.append(chunk_id)
            continue
        current.add(chunk_id)
        wanted = [new["access_level"], new["url"]]
        if details != wanted:
            changed.append((*wanted, chunk_id))

    with conn.cursor() as cur:
        cur.execute("DELETE FROM chunks WHERE chunk_id = ANY(%s)", (outdated,))
        cur.executemany(
            "UPDATE chunks SET access_level = %s, url = %s, updated_at = now() "
            "WHERE chunk_id = %s", changed)
    conn.commit()
    print(f"Already stored: {len(current)}. Removed: {len(outdated)}. Details updated: {len(changed)}.")
    return current, len(outdated)


def main() -> None:
    chunks = read_chunks()
    with connect() as conn:
        prepare_database(conn)
        current, removed = sync_existing(conn, chunks)

        # Similar lengths together means less padding, which is much faster.
        todo = sorted((c for k, c in chunks.items() if k not in current), key=lambda c: len(embed_text(c)))
        if todo:
            print(f"Embedding {len(todo)} chunks. You can stop with Ctrl+C and continue later.")
            model = load_model()  # the first run downloads the model
            insert = (f"INSERT INTO chunks ({', '.join(COLUMNS)}, embedding) "
                      f"VALUES ({', '.join(['%s'] * (len(COLUMNS) + 1))})")
            total_chars = sum(len(embed_text(c)) for c in todo)
            done_chars, started = 0, time.time()
            for i in range(0, len(todo), BATCH):
                batch = todo[i:i + BATCH]
                texts = [embed_text(c) for c in batch]
                vectors = list(model.embed(texts, batch_size=32))
                with conn.cursor() as cur:
                    cur.executemany(insert, [[c[k] for k in COLUMNS] + [v] for c, v in zip(batch, vectors, strict=True)])
                conn.commit()
                done_chars += sum(map(len, texts))
                left = (time.time() - started) * (total_chars / done_chars - 1) / 60
                print(f"\r{i + len(batch)}/{len(todo)} chunks, about {left:.0f} min left   ", end="", flush=True)
            print()

        count_words(conn)
        print("Chunks in the database:")
        counts = dict(conn.execute("SELECT access_level, count(*) FROM chunks GROUP BY 1").fetchall())
        for level in LEVELS:
            print(f"{level:10}{counts.get(level, 0):>8}")
        if sum(counts.values()) != len(chunks):
            raise SystemExit("The database doesn't match chunks.jsonl. Run this again.")

        commit = next(iter(chunks.values()))["source_commit"]
        conn.execute("INSERT INTO updates (source_commit, removed, embedded, total) VALUES (%s, %s, %s, %s)",
                     (commit, removed, len(todo), len(chunks)))
        conn.commit()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped. Finished batches are saved; run it again to continue.")
