"""Stay fresh: get the latest handbook and update only what changed.
Run from the project root:  python -m ingest.sync

Runs every pipeline step in order. Deleted pages are removed first, so they
disappear even if a later step stops, for example because a new handbook
section has no access level yet.
"""
import json
import subprocess
import time

from common import connect
from ingest import chunk, collect, load, tag


HANDBOOK_URL = "https://gitlab.com/gitlab-com/content-sites/handbook.git"


def download() -> None:
    """Get the newest handbook version, or the whole handbook the first time."""
    repo = str(collect.HANDBOOK_REPO)
    print("Getting the latest handbook...", flush=True)
    try:
        if (collect.HANDBOOK_REPO / ".git").exists():
            subprocess.run(["git", "-C", repo, "fetch", "--depth", "1", "origin", "HEAD"], check=True)
            subprocess.run(["git", "-C", repo, "reset", "--hard", "FETCH_HEAD"], check=True)
        else:
            subprocess.run(["git", "clone", "--quiet", "--depth", "1", HANDBOOK_URL, repo], check=True)
    except subprocess.CalledProcessError:
        raise SystemExit("Couldn't download the handbook. Nothing was changed in the database.")


def page_hashes() -> dict[str, str]:
    """Each collected page and the fingerprint of its text."""
    if not collect.OUTPUT.exists():
        return {}
    with collect.OUTPUT.open(encoding="utf-8") as f:
        return {p["path"]: p["content_hash"] for p in map(json.loads, f)}


def update_database() -> None:
    before = page_hashes()
    collect.main()
    after = page_hashes()

    with connect() as conn:
        load.prepare_database(conn)
        removed = load.remove_deleted_pages(conn, set(after))

    print(f"Deleted pages removed from the database: {removed}.")
    if before:  # there is nothing to compare with the first time
        added = after.keys() - before.keys()
        edited = {p for p in after.keys() & before.keys() if after[p] != before[p]}
        print(f"Pages added: {len(added)}. Edited: {len(edited)}.")

    tag.main()
    chunk.main()
    load.main()


def main() -> None:
    started = time.time()
    download()
    update_database()
    print(f"Up to date. Took {(time.time() - started) / 60:.1f} minutes.")


if __name__ == "__main__":
    main()
