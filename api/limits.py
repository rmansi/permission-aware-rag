"""Limits how many questions each visitor can ask."""
from threading import Lock


class Limiter:
    def __init__(self, max_questions: int, window_seconds: int) -> None:
        self.max_questions = max_questions
        self.window_seconds = window_seconds
        self.asked = {}  # visitor -> list of times they asked a question
        self.lock = Lock()  # questions can arrive together, so count one at a time

    def allow(self, visitor: str, now: float) -> bool:
        with self.lock:
            if len(self.asked) > 10_000:  # forget visitors who haven't asked recently
                self.asked = {v: ts for v, ts in self.asked.items() if now - ts[-1] < self.window_seconds}

            times = self.asked.get(visitor, [])
            recent = [t for t in times if now - t < self.window_seconds]

            if len(recent) >= self.max_questions:
                self.asked[visitor] = recent
                return False

            recent.append(now)
            self.asked[visitor] = recent
            return True


if __name__ == "__main__":
    limiter = Limiter(max_questions=3, window_seconds=3600)
    assert limiter.allow("ana", 0)
    assert limiter.allow("ana", 600)
    assert limiter.allow("ana", 1200)
    assert not limiter.allow("ana", 1800), "the 4th question should be blocked"
    assert limiter.allow("ben", 1800), "ben should not be affected by ana"
    assert limiter.allow("ana", 3900), "ana's first question is over an hour old"
    print("All good")
