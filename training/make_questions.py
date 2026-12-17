"""Step 1: write one practice question for each of 3,000 handbook passages.
Run from the project root:  python -m training.make_questions

A model trained to write search questions from a passage (doc2query) writes them,
so no API key is needed. Pages used by any test are skipped, so the training data
can't teach the reranker the answers to the tests.
"""
import json
import random
from pathlib import Path

import torch
from transformers import AutoModelForSeq2SeqLM, AutoTokenizer

CHUNKS = Path("data/chunks.jsonl")
OUTPUT = Path("data/training/questions.jsonl")
TEST_FILES = ["questions", "unseen_questions", "unanswerable", "past_bugs"]
WRITER = "castorini/doc2query-t5-base-msmarco"
PAGES = 3000  # one passage from each of this many pages


def test_pages() -> set[str]:
    pages = set()
    for name in TEST_FILES:
        with Path(f"evals/{name}.jsonl").open(encoding="utf-8") as f:
            pages |= {q["page"] for q in map(json.loads, f) if q.get("page")}
    return pages


def main() -> None:
    skip = test_pages()
    by_page = {}
    with CHUNKS.open(encoding="utf-8") as f:
        for chunk in map(json.loads, f):
            if chunk["path"] not in skip and len(chunk["text"]) >= 300:  # too short to ask about
                by_page.setdefault(chunk["path"], []).append(chunk)
    random.seed(7)
    pages = sorted(by_page)
    random.shuffle(pages)
    chosen = [random.choice(by_page[p]) for p in pages[:PAGES]]
    print(f"Skipped {len(skip)} test pages. Writing questions for {len(chosen)} passages.")

    tokenizer = AutoTokenizer.from_pretrained(WRITER)
    writer = AutoModelForSeq2SeqLM.from_pretrained(WRITER).eval()
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with OUTPUT.open("w", encoding="utf-8") as out:
        for start in range(0, len(chosen), 16):
            batch = chosen[start:start + 16]
            texts = [f"{c['title']}. {c['heading']}. {c['text']}" for c in batch]
            inputs = tokenizer(texts, max_length=384, truncation=True, padding=True, return_tensors="pt")
            with torch.no_grad():
                written = writer.generate(**inputs, max_length=48, do_sample=True, top_k=10)
            for chunk, question in zip(batch, tokenizer.batch_decode(written, skip_special_tokens=True)):
                out.write(json.dumps({"question": question, "chunk_id": chunk["chunk_id"],
                                      "path": chunk["path"]}) + "\n")
            print(f"\r{start + len(batch)}/{len(chosen)}", end="", flush=True)
    print(f"\nSaved to {OUTPUT}")


if __name__ == "__main__":
    main()
