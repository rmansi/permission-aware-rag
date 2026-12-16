"""Copy the finished local database to the online one.
Run from the project root:  python -m ingest.publish

Set PUBLISH_DATABASE_URL in .env first. The embeddings are copied, not made again.
If anything fails, the online database keeps its old data.
"""
import os
import time

import psycopg

import common
from ingest.load import COLUMNS, count_words, prepare_database

COPIED = ", ".join([*COLUMNS, "embedding", "updated_at"])


def counts(conn) -> dict[str, int]:
    return dict(conn.execute("SELECT access_level, count(*) FROM chunks GROUP BY 1 ORDER BY 1").fetchall())


def last_update(conn) -> tuple | None:
    return conn.execute("SELECT * FROM updates ORDER BY finished_at DESC LIMIT 1").fetchone()


def main() -> None:
    target = os.getenv("PUBLISH_DATABASE_URL")
    if not target:
        raise SystemExit("PUBLISH_DATABASE_URL is missing from .env.")
    if target == common.DATABASE_URL:
        raise SystemExit("PUBLISH_DATABASE_URL is your local database. Use the online one.")

    started = time.time()
    with common.connect() as local, psycopg.connect(target, connect_timeout=30) as online:
        wanted = counts(local)
        if not wanted:
            raise SystemExit("The local database is empty. Run python -m ingest.load first.")
        online.execute("CREATE EXTENSION IF NOT EXISTS vector")
        prepare_database(local)
        prepare_database(online)

        # The online database also updates itself every day. Copying older data over
        # it would bring deleted pages back.
        ours, theirs = last_update(local), last_update(online)
        if theirs and (not ours or ours[0] < theirs[0]):
            raise SystemExit("Stopped: the online database was updated more recently than this one.\n"
                             "Run python -m ingest.sync first, then publish again.")

        print(f"Copying {sum(wanted.values())} chunks...")
        online.execute("TRUNCATE chunks")
        with local.cursor().copy(f"COPY (SELECT {COPIED} FROM chunks) TO STDOUT") as source:
            with online.cursor().copy(f"COPY chunks ({COPIED}) FROM STDIN") as destination:
                for data in source:
                    destination.write(data)
        if counts(online) != wanted:
            online.rollback()
            raise SystemExit("The copy doesn't match the original, so it was undone.")
        if ours:
            online.execute("INSERT INTO updates VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING", ours)
        count_words(online)  # this also saves the copied chunks
        online.execute("ANALYZE chunks")
        online.execute("ANALYZE words")

    print(f"Published in {(time.time() - started) / 60:.1f} minutes: {wanted}")


if __name__ == "__main__":
    main()
