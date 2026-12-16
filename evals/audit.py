"""Check every stored page: is its level right, and does the database lock hold?
Run from the project root:  python -m evals.audit

Takes seconds and needs no embedding model. The daily update runs it on the live database.
"""
from common import LEVELS, allowed_levels, connect, reading_as
from ingest.tag import PREFIX, access_level


def rule_level(path: str) -> str:
    """The level the tagging rules give a page. The level stored in the database
    isn't trusted here, or a wrongly stored level could hide a leak."""
    parts = path.removeprefix(PREFIX).split("/")
    return access_level(path, parts[0] if len(parts) > 1 else "root")[0]


def audit(conn) -> tuple[set[str], list[str], list[dict]]:
    """Returns (stored pages, pages with the wrong level, pages visible past the lock)."""
    rows = conn.execute("SELECT DISTINCT path, access_level FROM chunks").fetchall()
    wrong_level = [path for path, level in rows if level != rule_level(path)]

    # Test the lock alone: ask for everything, with no filter at all.
    past_lock = []
    for role in LEVELS:
        with reading_as(conn, role):
            visible = [path for (path,) in conn.execute("SELECT DISTINCT path FROM chunks").fetchall()]
        past_lock += [{"role": role, "page": p} for p in visible if rule_level(p) not in allowed_levels(role)]
        if not visible:
            raise SystemExit(f"The database lock hides everything from {role}. Run python -m ingest.load.")
    return {path for path, _ in rows}, wrong_level, past_lock


def main() -> None:
    with connect() as conn:
        stored, wrong_level, past_lock = audit(conn)
    print(f"Pages checked: {len(stored)}")
    print(f"Stored with the wrong level: {len(wrong_level)}")
    print(f"Restricted pages visible past the database lock: {len(past_lock)}")
    if wrong_level or past_lock:
        raise SystemExit("FAILED: restricted content could reach the wrong role.")


if __name__ == "__main__":
    main()
