"""Find the chunks that best match a question, for one role.
Run from the project root:  python -m api.search "your question"
Or for a single role:       python -m api.search "your question" --role manager

Two searches are combined:
- vector search finds text with a similar meaning, even in different words
- keyword search finds exact terms, such as "WebEx" or "500 error"
Then a reranker reads the question and each of the top passages together, and puts
them in a new order.
"""
import argparse
import os
from functools import cache

from fastembed.rerank.cross_encoder import TextCrossEncoder

from api.spelling import fix_spelling
from common import LEVELS, allowed_levels, connect, load_model, reading_as

MODES = ["vector", "keyword", "hybrid", "rerank"]
# The free server has a tenth of a CPU, too little to rerank quickly, so it sets
# SEARCH_MODE=hybrid in render.yaml. Everywhere else the reranker is on.
DEFAULT_MODE = os.getenv("SEARCH_MODE", "rerank")

COLUMNS = ["chunk_id", "path", "title", "heading", "url", "access_level", "text"]
CANDIDATES = 50  # how many chunks each search puts forward when combining
# The usual value is 60, but that let pages ranked around 45th in both searches beat
# a page ranked 1st in one. A lower value keeps the best of each search near the top.
RRF_K = 10
SOURCES_PER_ANSWER = 12  # how many chunks the AI model gets to read
RERANK_MODEL = "Xenova/ms-marco-MiniLM-L-6-v2"
RERANK_DEPTH = 50  # how many hybrid results the reranker reorders

# In both queries the access filter is part of the query itself, so restricted
# text never leaves the database. Postgres also checks it again (see reading_as). There is no vector index on purpose: checking
# every allowed chunk is exact and quick enough at this size, while an index can
# miss results when it is combined with a filter.
VECTOR_QUERY = f"""
SELECT {", ".join(COLUMNS)}
FROM chunks
WHERE access_level = ANY(%(levels)s)
ORDER BY embedding <=> %(vector)s
LIMIT %(limit)s
"""

# Rare words count for more than common ones (this is called IDF). Word counts
# use only allowed chunks, so restricted pages can't affect the order either.
# The four weights are for body text, unused, headings and titles.
KEYWORD_QUERY = f"""
WITH words AS (
    SELECT lexeme FROM unnest(to_tsvector('english', %(question)s))
), hits AS (
    SELECT words.lexeme, chunk_id,
           ts_rank('{{0.4, 0.4, 0.6, 1.0}}', keywords, quote_literal(lexeme)::tsquery) AS rank
    FROM words JOIN chunks ON keywords @@ quote_literal(lexeme)::tsquery
    WHERE access_level = ANY(%(levels)s)
), rarity AS (
    SELECT lexeme, ln(1 + (SELECT count(*) FROM chunks WHERE access_level = ANY(%(levels)s))::float
                          / count(*)) AS idf
    FROM hits GROUP BY lexeme
), best AS (
    SELECT chunk_id, sum(idf * rank) AS score
    FROM hits JOIN rarity USING (lexeme)
    GROUP BY chunk_id ORDER BY score DESC, chunk_id LIMIT %(limit)s
)
SELECT {", ".join(COLUMNS)} FROM best JOIN chunks USING (chunk_id)
ORDER BY score DESC, chunk_id
"""


def combine(rankings: list[list[dict]]) -> list[dict]:
    """Merge ranked lists with Reciprocal Rank Fusion: a chunk scores 1 / (k + its
    position) in each list, so chunks that both searches like rise to the top."""
    scores, chunks = {}, {}
    for ranking in rankings:
        for position, chunk in enumerate(ranking, 1):
            key = chunk["chunk_id"]
            chunks[key] = chunk
            scores[key] = scores.get(key, 0) + 1 / (RRF_K + position)

    return [chunks[key] for key in sorted(scores, key=scores.get, reverse=True)]


@cache
def load_reranker() -> TextCrossEncoder:
    return TextCrossEncoder(RERANK_MODEL)


def rerank(question: str, chunks: list[dict]) -> list[dict]:
    """A cross-encoder reads the question and each passage together, which is slower
    than comparing embeddings but better at telling which passage actually answers.
    It only reorders chunks the role was already allowed to see, so it can't add any."""
    top, rest = chunks[:RERANK_DEPTH], chunks[RERANK_DEPTH:]
    scores = list(load_reranker().rerank(question, [f"{c['title']} > {c['heading']}\n{c['text']}" for c in top]))
    order = sorted(range(len(top)), key=lambda i: scores[i], reverse=True)
    return [top[i] for i in order] + rest


def search(conn, model, question: str, role: str, limit: int = 5, mode: str = DEFAULT_MODE,
           spelling: bool = True) -> list[dict]:
    if mode not in MODES:
        raise ValueError(f"Unknown mode '{mode}'. Choose from {MODES}.")
    if spelling:
        question = fix_spelling(conn, question, role)
    values = {"levels": allowed_levels(role), "question": question,
              "limit": CANDIDATES if mode in ("hybrid", "rerank") else limit}

    def run(query: str) -> list[dict]:
        return [dict(zip(COLUMNS, row)) for row in conn.execute(query, values).fetchall()]

    if mode != "keyword":
        values["vector"] = next(iter(model.query_embed(question)))
    rankings = []
    with reading_as(conn, role):
        if mode != "keyword":
            rankings.append(run(VECTOR_QUERY))
        if mode != "vector":
            rankings.append(run(KEYWORD_QUERY))
    found = combine(rankings)
    if mode == "rerank":
        found = rerank(question, found)
    return found[:limit]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("question")
    parser.add_argument("--role", choices=LEVELS, help="leave out to compare every role")
    parser.add_argument("--mode", choices=MODES, default=DEFAULT_MODE)
    args = parser.parse_args()

    model = load_model()
    with connect() as conn:
        for role in [args.role] if args.role else LEVELS:
            print(f"\n=== {role.upper()} ===")
            for position, r in enumerate(search(conn, model, args.question, role, mode=args.mode), 1):
                print(f"{position}. [{r['access_level']}]  {r['title']} > {r['heading']}")
                print(f"      {r['url']}")


if __name__ == "__main__":
    main()
