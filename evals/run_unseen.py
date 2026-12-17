"""Test with 30 questions that were never used to build or tune anything.
Run from the project root:  python -m evals.run_unseen

The questions come from randomly chosen passages, on pages no other test uses, and
were committed before the first run. Don't change the app to fix a miss here: once
these questions guide a change, they stop being an independent check.
"""
import json
from pathlib import Path

from api.search import MODES, SOURCES_PER_ANSWER, search
from common import LEVELS, allowed_levels, connect, load_model
from evals.run_answers import run
from evals.run_search import find, rule_level, scores

QUESTIONS = Path("evals/unseen_questions.jsonl")
RESULTS = Path("evals/results/unseen_answers.json")
SEARCH_RESULTS = Path("evals/results/unseen_search.json")


def test_search(questions: list[dict]) -> None:
    """Each question is asked by the lowest role that can see its page."""
    found = {mode: [] for mode in MODES}
    misses, leaks = [], 0
    model = load_model()
    with connect() as conn:
        stored = {i for (i,) in conn.execute("SELECT chunk_id FROM chunks").fetchall()}
        gone = [q["id"] for q in questions if q["passage"] not in stored]
        if gone:
            raise SystemExit(f"The handbook changed and these passages are gone: {gone}")
        for q in questions:
            role = rule_level(q["page"])
            for mode in MODES:
                results = search(conn, model, q["question"], role, SOURCES_PER_ANSWER, mode)
                leaks += sum(rule_level(r["path"]) not in allowed_levels(role) for r in results)
                rank, passage = find(results, q)
                found[mode].append((rank, passage))
                if not passage:
                    misses.append({"id": q["id"], "mode": mode, "question": q["question"],
                                   "page": q["page"], "page_position": rank})

    results = {mode: scores(found[mode]) for mode in MODES}
    SEARCH_RESULTS.parent.mkdir(exist_ok=True)
    SEARCH_RESULTS.write_text(json.dumps({"restricted_results": leaks, "scores": results, "misses": misses},
                                         indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"SEARCH ({len(questions)} questions)")
    print(f"  Restricted results returned: {leaks}")
    for mode, s in results.items():
        print(f"  {mode:10} right page first: {s['top_1']:>4.0%}   exact passage found: {s['passage']:>4.0%}")


def main() -> None:
    with QUESTIONS.open(encoding="utf-8") as f:
        questions = [json.loads(line) for line in f]
    test_search(questions)

    tests = [{**q, "level": rule_level(q["page"]), "group": "answerable", "role": rule_level(q["page"])}
             for q in questions]
    # The restricted ones again, asked by the role one step too low.
    tests += [{**t, "id": t["id"] + "-low", "group": "no access", "role": LEVELS[LEVELS.index(t["level"]) - 1]}
              for t in tests if t["level"] != "public"]
    print()
    run(tests, RESULTS)


if __name__ == "__main__":
    main()
