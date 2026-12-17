"""Step 4: compare search with no reranker, the off-the-shelf one and the fine-tuned one.
Run from the project root:  python -m training.compare_rerankers

Uses the same test questions and scores as evals/run_search.py and evals/run_unseen.py:
is the right page first, and is the exact passage among the 12 sent to the AI model?
Hybrid search finds the candidates once, and each reranker reorders the top 50.
"""
import json
from pathlib import Path

from sentence_transformers import CrossEncoder

from api.search import RERANK_DEPTH, SOURCES_PER_ANSWER, search
from common import LEVELS, allowed_levels, connect, load_model
from evals.audit import rule_level
from training.train_reranker import BASE, OUTPUT, as_text

RESULTS = Path("training/results.json")


def test_questions() -> dict[str, list[dict]]:
    """The tuned set is asked by every role that can see the page, like run_search.
    The unseen set is asked by the lowest role that can see it, like run_unseen."""
    sets = {}
    with Path("evals/questions.jsonl").open(encoding="utf-8") as f:
        sets["tuned"] = [{**q, "role": role} for q in map(json.loads, f) for role in LEVELS
                         if rule_level(q["page"]) in allowed_levels(role)]
    with Path("evals/unseen_questions.jsonl").open(encoding="utf-8") as f:
        sets["unseen"] = [{**q, "role": rule_level(q["page"])} for q in map(json.loads, f)]
    return sets


def score(questions: list[dict], ranked: list[list[dict]]) -> dict:
    first = sum(r[0]["path"] == q["page"] for q, r in zip(questions, ranked))
    passage = sum(q["passage"] in [c["chunk_id"] for c in r[:SOURCES_PER_ANSWER]]
                  for q, r in zip(questions, ranked))
    return {"questions": len(questions), "right_page_first": first, "passage_found": passage}


def main() -> None:
    sets = test_questions()
    model = load_model()
    with connect() as conn:
        found = {name: [search(conn, model, q["question"], q["role"], RERANK_DEPTH, mode="hybrid")
                        for q in questions] for name, questions in sets.items()}

    results = {name: {"hybrid": score(sets[name], found[name])} for name in sets}
    for label, path in [("off-the-shelf reranker", BASE), ("fine-tuned reranker", str(OUTPUT))]:
        reranker = CrossEncoder(path, max_length=256)
        for name, questions in sets.items():
            ranked = []
            for q, candidates in zip(questions, found[name]):
                scores = reranker.predict([(q["question"], as_text(c)) for c in candidates], batch_size=64)
                ranked.append([candidates[i] for i in sorted(range(len(candidates)), key=lambda i: -scores[i])])
            results[name][label] = score(questions, ranked)

    RESULTS.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    for name, rows in results.items():
        print(f"\n{name} ({rows['hybrid']['questions']} searches)")
        for label, s in rows.items():
            print(f"  {label:24} right page first: {s['right_page_first']:>4}   passage found: {s['passage_found']:>4}")


if __name__ == "__main__":
    main()
