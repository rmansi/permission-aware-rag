"""Test that edits, deletions and access changes really reach the search.
Run from the project root:  python -m evals.run_fresh

Builds a tiny made-up handbook in a temporary folder and a temporary database,
then changes it step by step with the real pipeline. Your own data isn't touched.
Uses no AI model API.
"""
import contextlib
import io
import os
import sys
import tempfile
from pathlib import Path

import psycopg
from psycopg import conninfo

import common
from api.search import MODES, search
from ingest import chunk, collect, load, sync, tag

TEST_DB = "rag_fresh_test"
QUESTION = "What is the yearly budget for zebra snacks?"
SNACKS = "content/handbook/about/zebra-snacks.md"
FILLER = " This paragraph only makes the page long enough to be collected by the pipeline."

failed = []


def check(name: str, passed: bool) -> None:
    print(f"{'PASS' if passed else 'FAIL'}  {name}")
    if not passed:
        failed.append(name)


def run_sync() -> str:
    """Run the real update, without the download. Returns the error, if it stopped."""
    with contextlib.redirect_stdout(io.StringIO()):
        try:
            sync.update_database()
        except SystemExit as error:
            return str(error)
    return ""


def found(model, role: str) -> list[dict]:
    """Snack page results from every kind of search."""
    with common.connect() as conn:
        return [r for mode in MODES for r in search(conn, model, QUESTION, role, 8, mode) if r["path"] == SNACKS]


def stored_pages() -> int:
    with common.connect() as conn:
        return conn.execute("SELECT count(DISTINCT path) FROM chunks").fetchone()[0]


def run_steps(handbook: Path) -> None:
    def write(section: str, name: str, text: str) -> None:
        page = handbook / "content" / "handbook" / section / f"{name}.md"
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text(f"---\ntitle: {name}\n---\n\n## {name}\n\n{text}{FILLER}\n", encoding="utf-8")

    model = common.load_model()
    load.load_model = lambda: model  # load it once, not for every step
    for i in range(12):
        write("about", f"filler-{i}", f"Page {i} is about gardening topic number {i}.")

    write("about", "zebra-snacks", "The yearly budget for zebra snacks is 40 dollars.")
    error = run_sync()
    results = found(model, "public")
    check("A new page can be found", not error and bool(results) and all("40 dollars" in r["text"] for r in results))

    write("about", "zebra-snacks", "The yearly budget for zebra snacks is 75 dollars.")
    run_sync()
    results = found(model, "public")
    check("An edited page shows the new text", bool(results) and all("75 dollars" in r["text"] for r in results))
    with common.connect() as conn:
        old = conn.execute("SELECT count(*) FROM chunks WHERE text LIKE '%40 dollars%'").fetchone()[0]
    check("The old text is gone from the database", old == 0)

    tag.PATH_LEVELS["about/zebra-snacks"] = "manager"
    run_sync()
    check("A page made manager-only is hidden from lower roles",
          not found(model, "public") and not found(model, "employee"))
    check("Managers can still find it", bool(found(model, "manager")))

    del tag.PATH_LEVELS["about/zebra-snacks"]
    (handbook / SNACKS).unlink()
    write("brand-new-section", "surprise", "A page in a section that has no access level yet.")
    before = stored_pages()
    error = run_sync()
    check("A section with no access level stops the update", "No access level" in error)
    check("A deleted page is gone for every role, even when the update stops",
          not any(found(model, role) for role in common.LEVELS) and stored_pages() == before - 1)
    check("The page with no access level was not stored", stored_pages() == 12)

    for page in (handbook / "content" / "handbook").rglob("*.md"):
        if page.stem not in ("filler-0", "filler-1"):
            page.unlink()
    error = run_sync()
    check("A broken download doesn't wipe the database", "Stopped" in error and stored_pages() == 12)


def main() -> None:
    admin_url = common.DATABASE_URL
    drop = f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)"
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(drop)
        admin.execute(f"CREATE DATABASE {TEST_DB}")

    home = Path.cwd()
    try:
        with tempfile.TemporaryDirectory() as folder:
            # Point every step at the temporary data and database.
            common.DATABASE_URL = conninfo.make_conninfo(admin_url, dbname=TEST_DB)
            os.chdir(folder)
            (Path(folder) / "data").mkdir()
            tag.SECTION_TO_LEVEL = {"about": "public"}
            tag.PATH_LEVELS = {}
            try:
                run_steps(collect.HANDBOOK_REPO)
            finally:
                os.chdir(home)  # Windows can't delete the folder we are in
    finally:
        with psycopg.connect(admin_url, autocommit=True) as admin:
            admin.execute(drop)

    if failed:
        sys.exit(f"\nFAILED: {len(failed)} check(s).")
    print("\nAll checks passed.")


if __name__ == "__main__":
    main()
