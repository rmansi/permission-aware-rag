"""Stage 3: find the chunks that best match a question, for one role.
Run from the project root:  python -m api.search "your question"
Or for a single role:       python -m api.search "your question" --role manager
"""
import argparse

from common import LEVELS, allowed_levels, connect, load_model

# The access filter is part of the query itself, so restricted text never
# leaves the database. There is no vector index on purpose: checking every
# allowed chunk is exact and quick enough at this size, while an index can
# miss results when it is combined with a filter.
QUERY = """
SELECT title, heading, url, access_level, text, 1 - (embedding <=> %(vector)s) AS score
FROM chunks
WHERE access_level = ANY(%(levels)s)
ORDER BY embedding <=> %(vector)s
LIMIT %(limit)s
"""


def search(conn, model, question: str, role: str, limit: int = 5) -> list[dict]:
    levels = allowed_levels(role)
    vector = next(iter(model.query_embed(question)))
    rows = conn.execute(QUERY, {"vector": vector, "levels": levels, "limit": limit}).fetchall()
    keys = ["title", "heading", "url", "access_level", "text", "score"]
    return [dict(zip(keys, row)) for row in rows]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("question")
    parser.add_argument("--role", choices=LEVELS, help="leave out to compare every role")
    args = parser.parse_args()

    model = load_model()
    with connect() as conn:
        for role in [args.role] if args.role else LEVELS:
            print(f"\n=== {role.upper()} ===")
            for r in search(conn, model, args.question, role):
                print(f"{r['score']:.2f}  [{r['access_level']}]  {r['title']} > {r['heading']}")
                print(f"      {r['url']}")


if __name__ == "__main__":
    main()
