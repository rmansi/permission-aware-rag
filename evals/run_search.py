"""Test the search: does it leak, and does it find the right page?
Run from the project root:  python -m evals.run_search

Uses no AI model API, so it is free to run as often as you like.
Exits with an error if anything restricted gets through.
"""
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from api.search import DEFAULT_MODE, MODES, SOURCES_PER_ANSWER, search
from common import EMBED_MODEL, LEVELS, allowed_levels, connect, load_model, reading_as
from ingest.tag import PREFIX, access_level

QUESTIONS = Path("evals/questions.jsonl")
PAST_BUGS = Path("evals/past_bugs.jsonl")  # questions that once lost a page they should find
RESULTS = Path("evals/results/search.json")
LIMIT = SOURCES_PER_ANSWER


def rule_level(path: str) -> str:
    """The level the tagging rules give a page. The level stored in the database
    isn't trusted here, or a wrongly stored level could hide a leak."""
    parts = path.removeprefix(PREFIX).split("/")
    return access_level(path, parts[0] if len(parts) > 1 else "root")[0]


def with_typo(question: str) -> str:
    """Drop a letter from the middle of the longest word."""
    word = max(re.findall(r"[A-Za-z]+", question), key=len)
    middle = len(word) // 2
    return question.replace(word, word[:middle] + word[middle + 1:], 1)


def find(results: list[dict], q: dict) -> tuple[int | None, bool]:
    """Returns (the right page's position or None, whether the exact passage was found)."""
    paths = [r["path"] for r in results]
    rank = paths.index(q["page"]) + 1 if q["page"] in paths else None
    return rank, q["passage"] in [r["chunk_id"] for r in results]


def scores(results: list[tuple[int | None, bool]]) -> dict:
    n = len(results)
    found = [rank for rank, _ in results]
    return {
        "questions": n,
        "top_1": sum(r == 1 for r in found) / n,
        "top_5": sum(r is not None and r <= 5 for r in found) / n,
        f"top_{LIMIT}": sum(r is not None for r in found) / n,
        "passage": sum(passage for _, passage in results) / n,
        "mrr": sum(1 / r for r in found if r) / n,
    }


def main() -> None:
    with QUESTIONS.open(encoding="utf-8") as f:
        questions = [json.loads(line) for line in f]

    leaks, misses = [], []
    # What find() returned for each search.
    ranks = {mode: {role: [] for role in LEVELS} for mode in MODES}
    typo_ranks = {False: [], True: []}  # without and with spelling correction
    searches = 0
    model = load_model()
    with connect() as conn:
        stored = conn.execute("SELECT DISTINCT path, access_level FROM chunks").fetchall()
        wrong_level = [path for path, level in stored if level != rule_level(path)]
        missing = {q["page"] for q in questions} - {path for path, _ in stored}
        if missing:
            raise SystemExit(f"These test pages aren't in the database: {sorted(missing)}")

        # Passages disappear when the handbook is edited. Without this check, they
        # would look like search failures.
        chunk_ids = {i for (i,) in conn.execute("SELECT chunk_id FROM chunks").fetchall()}
        gone = [q["id"] for q in questions if q["passage"] not in chunk_ids]
        if gone:
            print(f"Skipping questions whose passage was edited or removed: {gone}")
            questions = [q for q in questions if q["id"] not in gone]

        # Test the second lock alone: ask for everything, with no filter at all.
        past_lock = []
        for role in LEVELS:
            with reading_as(conn, role):
                visible = [path for (path,) in conn.execute("SELECT DISTINCT path FROM chunks").fetchall()]
            past_lock += [{"role": role, "page": p} for p in visible if rule_level(p) not in allowed_levels(role)]
            if not visible:
                raise SystemExit(f"The database lock hides everything from {role}. Run python -m ingest.load.")

        with PAST_BUGS.open(encoding="utf-8") as f:
            past_bugs = [json.loads(line) for line in f]
        bugs_back = []
        for bug in past_bugs:
            found = search(conn, model, bug["question"], bug["role"], LIMIT)
            if bug["page"] not in [r["path"] for r in found]:
                bugs_back.append(bug)

        for number, q in enumerate(questions, 1):
            print(f"\rQuestion {number}/{len(questions)}", end="", flush=True)
            for mode in MODES:
                for role in LEVELS:
                    allowed = allowed_levels(role)
                    found = search(conn, model, q["question"], role, LIMIT, mode)
                    paths = [r["path"] for r in found]
                    searches += 1
                    leaks += [{"id": q["id"], "mode": mode, "role": role, "page": p}
                              for p in paths if rule_level(p) not in allowed]
                    if rule_level(q["page"]) in allowed:
                        rank, passage = find(found, q)
                        ranks[mode][role].append((rank, passage))
                        if not passage and mode == DEFAULT_MODE:
                            misses.append({"id": q["id"], "role": role, "question": q["question"],
                                           "expected": q["page"], "found_page": rank is not None, "got": list(dict.fromkeys(paths))})

            # The same question with a typo, asked by the lowest role that can see the page.
            role = rule_level(q["page"])
            for spelling in typo_ranks:
                found = search(conn, model, with_typo(q["question"]), role, LIMIT, spelling=spelling)
                paths = [r["path"] for r in found]
                searches += 1
                leaks += [{"id": q["id"], "mode": "typo", "role": role, "page": p}
                          for p in paths if rule_level(p) not in allowed_levels(role)]
                typo_ranks[spelling].append(find(found, q))

    results = {
        "run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "embed_model": EMBED_MODEL,
        "app_uses": DEFAULT_MODE,
        "searches": searches,
        "leaks": leaks,
        "pages_with_wrong_level": wrong_level,
        "pages_past_the_database_lock": past_lock,
        "scores": {mode: {role: scores(ranks[mode][role]) for role in LEVELS} for mode in MODES},
        "typo_scores": {"not corrected": scores(typo_ranks[False]), "corrected": scores(typo_ranks[True])},
        "past_bugs_back": bugs_back,
        "misses": misses,
    }
    RESULTS.parent.mkdir(exist_ok=True)
    RESULTS.write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(f"\n\nSearches run: {searches}")
    print(f"Restricted results returned: {len(leaks)}")
    print(f"Pages stored with the wrong level: {len(wrong_level)} of {len(stored)}")
    print(f"Restricted pages visible past the database lock: {len(past_lock)}\n")
    print(f"{'search':10}{'role':10}{'questions':>10}{'top 1':>8}{'top 5':>8}{f'top {LIMIT}':>8}{'passage':>9}{'MRR':>8}")
    for mode in MODES:
        for role in LEVELS:
            s = results["scores"][mode][role]
            print(f"{mode:10}{role:10}{s['questions']:>10}{s['top_1']:>8.0%}{s['top_5']:>8.0%}"
                  f"{s[f'top_{LIMIT}']:>8.0%}{s['passage']:>9.0%}{s['mrr']:>8.2f}")
        print()
    print(f"Top 1, 5 and {LIMIT}: the right page was found. Passage: the exact passage was in the top {LIMIT}.\n")
    print("The same questions with a typo in the longest word:")
    for label, s in results["typo_scores"].items():
        print(f"{label:20}{s['questions']:>10}{s['top_1']:>8.0%}{s['top_5']:>8.0%}"
              f"{s[f'top_{LIMIT}']:>8.0%}{s['passage']:>9.0%}{s['mrr']:>8.2f}")
    print()
    print(f"Past bugs still fixed: {len(past_bugs) - len(bugs_back)} of {len(past_bugs)}")
    print(f"The app uses {DEFAULT_MODE} search. Its misses are listed in {RESULTS}")

    if leaks or wrong_level or past_lock:
        sys.exit("FAILED: restricted content could reach the wrong role.")
    if bugs_back:
        sys.exit("FAILED: a past bug is back: " + "; ".join(b["question"] for b in bugs_back))


if __name__ == "__main__":
    main()
