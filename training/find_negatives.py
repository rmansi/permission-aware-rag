"""Step 2: search with each practice question, to find wrong passages that look right.
Run from the project root:  python -m training.find_negatives

Training on these "hard negatives" teaches the reranker the difference between a
passage on the right topic and the passage that actually answers.
Searches as a manager, so every page can be used.
"""
import json
from pathlib import Path

from api.search import search
from common import connect, load_model

QUESTIONS = Path("data/training/questions.jsonl")
OUTPUT = Path("data/training/negatives.jsonl")
DEPTH = 30


def main() -> None:
    with QUESTIONS.open(encoding="utf-8") as f:
        questions = [json.loads(line) for line in f]
    model = load_model()
    with connect() as conn, OUTPUT.open("w", encoding="utf-8") as out:
        for number, q in enumerate(questions, 1):
            found = search(conn, model, q["question"], "manager", DEPTH, mode="hybrid")
            # Other passages from the same page may answer too, so they aren't used as wrong ones.
            wrong = [r["chunk_id"] for r in found if r["path"] != q["path"]]
            out.write(json.dumps({**q, "wrong": wrong}) + "\n")
            print(f"\r{number}/{len(questions)}", end="", flush=True)
    print(f"\nSaved to {OUTPUT}")


if __name__ == "__main__":
    main()
