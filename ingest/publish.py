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
        prepare_database(online)

        print(f"Copying {sum(wanted.values())} chunks...")
        online.execute("TRUNCATE chunks")
        with local.cursor().copy(f"COPY (SELECT {COPIED} FROM chunks) TO STDOUT") as source:
            with online.cursor().copy(f"COPY chunks ({COPIED}) FROM STDIN") as destination:
                for data in source:
                    destination.write(data)
        if counts(online) != wanted:
            online.rollback()
            raise SystemExit("The copy doesn't match the original, so it was undone.")
        count_words(online)  # this also saves the copied chunks
        online.execute("ANALYZE chunks")
        online.execute("ANALYZE words")

    print(f"Published in {(time.time() - started) / 60:.1f} minutes: {wanted}")


if __name__ == "__main__":
    main()
