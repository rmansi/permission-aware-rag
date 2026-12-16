"""Fixes likely typos in a question, so search can still find the right pages.

A word is only changed if it is rare in the handbook and a very similar word is
far more common. Short words are left alone, because too many of them look alike
("cells" and "calls").
"""
import re

from common import reading_as

RARE = 10           # words in more chunks than this are never changed
TIMES_COMMONER = 50  # how much more common the replacement has to be

# Words come from the `words` table, which has the same database lock as the
# chunks. So a correction can never reveal a word from a restricted page.
COUNTS = "SELECT word, sum(chunks)::int FROM words WHERE word = ANY(%s) GROUP BY word"
SIMILAR = """
SELECT word, levenshtein_less_equal(word, %(word)s, 2) AS distance, sum(chunks)::int AS total
FROM words
WHERE left(word, 1) = left(%(word)s, 1) AND levenshtein_less_equal(word, %(word)s, 2) <= 2
GROUP BY word HAVING sum(chunks) >= %(at_least)s
ORDER BY total DESC
"""


def is_swap(a: str, b: str) -> bool:
    """True if two neighbouring letters are swapped, as in recieve and receive."""
    different = [i for i in range(len(a)) if a[i] != b[i]] if len(a) == len(b) else []
    return (len(different) == 2 and different[1] == different[0] + 1
            and a[different[0]] == b[different[1]] and a[different[1]] == b[different[0]])


def best_match(conn, word: str, count: int) -> str | None:
    at_least = max(count, 1) * TIMES_COMMONER
    for other, distance, _ in conn.execute(SIMILAR, {"word": word, "at_least": at_least}).fetchall():
        one_slip = distance == 1 or is_swap(word, other)
        # Two separate slips need a long word that the handbook never uses.
        if one_slip or (len(word) >= 8 and count == 0):
            return other
    return None


def fix_spelling(conn, question: str, role: str) -> str:
    words = {w.lower() for w in re.findall(r"\b[A-Za-z]{6,}\b", question)}
    if not words:
        return question
    with reading_as(conn, role):
        counts = dict(conn.execute(COUNTS, (list(words),)).fetchall())
        fixes = {w: best_match(conn, w, counts.get(w, 0)) for w in words if counts.get(w, 0) <= RARE}

    def replace(match: re.Match) -> str:
        return fixes.get(match.group().lower()) or match.group()

    return re.sub(r"\b[A-Za-z]{6,}\b", replace, question)
