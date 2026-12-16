"""Save each search's raw rankings, so ways of combining them can be compared offline.
Run from the project root:  python -m evals.save_rankings
"""
import json
from pathlib import Path

from api.search import search
from common import LEVELS, allowed_levels, connect, load_model
from evals.run_search import QUESTIONS, rule_level

OUTPUT = Path("data/rankings.json")
DEPTH = 100
# Questions that went wrong in the app. They have no single right page.
EXTRA = [
    "how does talent assessment work?",
    "How does the talent assessment work?",
    "How does the talent assesment work?",
]


def main() -> None:
    with QUESTIONS.open(encoding="utf-8") as f:
        questions = [json.loads(line) for line in f]
    questions += [{"id": f"x{i}", "question": q, "page": None} for i, q in enumerate(EXTRA, 1)]

    saved = []
    model = load_model()
    with connect() as conn:
        for number, q in enumerate(questions, 1):
            print(f"\rQuestion {number}/{len(questions)}", end="", flush=True)
            for role in LEVELS:
                if q["page"] and rule_level(q["page"]) not in allowed_levels(role):
                    continue
                rankings = {
                    mode: [[r["chunk_id"], r["path"]] for r in search(conn, model, q["question"], role, DEPTH, mode)]
                    for mode in ("vector", "keyword")
                }
                saved.append({"id": q["id"], "role": role, "page": q["page"], **rankings})
    OUTPUT.write_text(json.dumps(saved), encoding="utf-8")
    print(f"\nSaved {len(saved)} rankings to {OUTPUT}")


if __name__ == "__main__":
    main()
