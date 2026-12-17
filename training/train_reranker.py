"""Step 3: fine-tune the reranker on the practice questions.
Run from the project root:  python -m training.train_reranker

Starts from the same model the app uses (MiniLM-L6 trained on MS MARCO web searches)
and trains it for one pass on handbook questions: the right passage, and four wrong
ones that search ranked highly. 200 questions are held back to check the training.
Takes about an hour on a 4-core laptop CPU.
"""
import json
import random
from pathlib import Path

from sentence_transformers import CrossEncoder, InputExample
from torch.utils.data import DataLoader

NEGATIVES = Path("data/training/negatives.jsonl")
CHUNKS = Path("data/chunks.jsonl")
OUTPUT = Path("data/training/reranker")
BASE = "cross-encoder/ms-marco-MiniLM-L6-v2"
HELD_BACK = 200
WRONG_PER_QUESTION = 4


def as_text(chunk: dict) -> str:
    return f"{chunk['title']} > {chunk['heading']}\n{chunk['text']}"  # the same text the app reranks


def mrr(reranker: CrossEncoder, questions: list[dict], chunks: dict) -> float:
    """Average of 1 / the right passage's position among it and 19 wrong ones."""
    total = 0
    for q in questions:
        options = [chunks[i] for i in q["wrong"][:19]] + [chunks[q["chunk_id"]]]
        scores = reranker.predict([(q["question"], as_text(c)) for c in options], batch_size=64)
        total += 1 / (1 + sum(s > scores[-1] for s in scores[:-1]))
    return total / len(questions)


def main() -> None:
    with CHUNKS.open(encoding="utf-8") as f:
        chunks = {c["chunk_id"]: c for c in map(json.loads, f)}
    with NEGATIVES.open(encoding="utf-8") as f:
        questions = [q for q in map(json.loads, f) if q["chunk_id"] in chunks]
    random.seed(7)
    random.shuffle(questions)
    check, train = questions[:HELD_BACK], questions[HELD_BACK:]

    examples = []
    for q in train:
        examples.append(InputExample(texts=[q["question"], as_text(chunks[q["chunk_id"]])], label=1.0))
        wrong = q["wrong"][:20]
        for i in random.sample(wrong, min(WRONG_PER_QUESTION, len(wrong))):
            examples.append(InputExample(texts=[q["question"], as_text(chunks[i])], label=0.0))
    print(f"{len(examples)} training pairs from {len(train)} questions")

    reranker = CrossEncoder(BASE, num_labels=1, max_length=256)
    print(f"Held-back MRR before: {mrr(reranker, check, chunks):.3f}")
    reranker.fit(train_dataloader=DataLoader(examples, shuffle=True, batch_size=16), epochs=1,
                 warmup_steps=100, optimizer_params={"lr": 2e-5})
    print(f"Held-back MRR after:  {mrr(reranker, check, chunks):.3f}")
    reranker.save(str(OUTPUT))
    print(f"Saved to {OUTPUT}")


if __name__ == "__main__":
    main()
