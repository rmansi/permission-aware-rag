"""Test that edits, deletions and access changes really reach the search.
Run from the project root:  python -m evals.run_fresh

Changes a tiny made-up handbook step by step with the real pipeline, in a
temporary folder and database. Uses no AI model API.
"""
import common
from api.search import MODES, search
from evals.sandbox import Checks, run_sync, sandbox, write_page
from ingest import collect, tag

QUESTION = "What is the yearly budget for zebra snacks?"
SNACKS = "content/handbook/about/zebra-snacks.md"


def found(model, role: str) -> list[dict]:
    """Snack page results from every kind of search."""
    with common.connect() as conn:
        return [r for mode in MODES for r in search(conn, model, QUESTION, role, 8, mode) if r["path"] == SNACKS]


def stored_pages() -> int:
    with common.connect() as conn:
        return conn.execute("SELECT count(DISTINCT path) FROM chunks").fetchone()[0]


def run_steps(model, check: Checks) -> None:
    for i in range(12):
        write_page("about", f"filler-{i}", f"Page {i} is about gardening topic number {i}.")

    write_page("about", "zebra-snacks", "The yearly budget for zebra snacks is 40 dollars.")
    error = run_sync()
    results = found(model, "public")
    check("A new page can be found", not error and bool(results) and all("40 dollars" in r["text"] for r in results))

    write_page("about", "zebra-snacks", "The yearly budget for zebra snacks is 75 dollars.")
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
    (collect.HANDBOOK_REPO / SNACKS).unlink()
    write_page("brand-new-section", "surprise", "A page in a section that has no access level yet.")
    before = stored_pages()
    error = run_sync()
    check("A section with no access level stops the update", "No access level" in error)
    check("A deleted page is gone for every role, even when the update stops",
          not any(found(model, role) for role in common.LEVELS) and stored_pages() == before - 1)
    check("The page with no access level was not stored", stored_pages() == 12)

    for page in collect.CONTENT_DIR.rglob("*.md"):
        if page.stem not in ("filler-0", "filler-1"):
            page.unlink()
    error = run_sync()
    check("A broken download doesn't wipe the database", "Stopped" in error and stored_pages() == 12)


def main() -> None:
    check = Checks()
    with sandbox({"about": "public"}, {}) as model:
        run_steps(model, check)
    check.finish()


if __name__ == "__main__":
    main()
