"""The web app: a chat page and the /ask endpoint behind it.
Run from the project root:  python -m uvicorn api.main:app
Then open http://127.0.0.1:8000
"""
import logging
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

import openai
import psycopg
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from api import stats
from api.answer import NOT_FOUND, SetupError, answer
from api.limits import Limiter
from common import connect, load_model

WEB = Path(__file__).parent.parent / "web"
log = logging.getLogger("uvicorn.error")
state = {}

# Protects the free AI allowance. Only switched on for the public site.
LIMITS_ON = os.getenv("LIMIT_QUESTIONS") == "on"
per_visitor = Limiter(max_questions=10, window_seconds=60 * 60)
for_everyone = Limiter(max_questions=100, window_seconds=24 * 60 * 60)


@asynccontextmanager
async def lifespan(app: FastAPI):
    state["model"] = load_model()  # load once, not for every question
    yield


app = FastAPI(title="Permission-aware RAG", lifespan=lifespan)


class Question(BaseModel):
    question: str = Field(min_length=3, max_length=1000)
    # Demo only: the visitor picks a role. A real app must take the role from
    # the signed-in user's account, never from the request.
    role: Literal["public", "employee", "manager"] = "public"


@app.get("/")
def page() -> FileResponse:
    return FileResponse(WEB / "index.html")


@app.get("/stats")
def stats_page() -> FileResponse:
    return FileResponse(WEB / "stats.html")


@app.get("/api/stats")
def stats_data() -> dict:
    try:
        return stats.summary()
    except psycopg.Error:
        log.exception("Couldn't read the stats")
        raise HTTPException(503, "The stats aren't available right now.")


def check_limits(request: Request) -> None:
    # Render is behind Cloudflare, which sets this header itself. The more common
    # X-Forwarded-For can be faked by the visitor.
    visitor = request.headers.get("cf-connecting-ip") or request.client.host
    now = time.time()
    if not per_visitor.allow(visitor, now):
        raise HTTPException(429, "You've asked 10 questions in the last hour. Please come back a bit later.")
    if not for_everyone.allow("everyone", now):
        raise HTTPException(429, "This demo has reached its limit of 100 questions a day. Please try again tomorrow.")


@app.post("/ask")
def ask(body: Question, request: Request, background: BackgroundTasks) -> dict:
    if LIMITS_ON:
        check_limits(request)
    started = time.monotonic()
    try:
        result = get_answer(body)
    except HTTPException:
        stats.record(body.role, "error", time.monotonic() - started)
        raise
    not_found = NOT_FOUND in result["answer"].replace("\u2019", "'")
    background.add_task(  # after the reply is sent, so the visitor doesn't wait for it
        stats.record, body.role, "not found" if not_found else "answered", time.monotonic() - started,
        backup=result["model"] != os.getenv("LLM_MODEL"), stopped=result.pop("stopped"),
    )
    return result


def get_answer(body: Question) -> dict:
    """Answer the question, turning every known problem into a clear message."""
    try:
        with connect() as conn:
            return answer(conn, state["model"], body.question, body.role)
    except SetupError as error:
        raise HTTPException(500, str(error))
    except psycopg.Error:
        log.exception("Database error. On your own computer, check that the ragdb container is running")
        raise HTTPException(503, "The database isn't available right now. Try again in a minute.")
    except openai.RateLimitError:
        raise HTTPException(429, "The AI model's usage limit was reached. Wait a minute and try again.")
    except openai.APITimeoutError:
        raise HTTPException(504, "The AI model took too long to answer. Try again.")
    except openai.InternalServerError:
        raise HTTPException(503, "The AI model is busy right now. Wait a minute and try again.")
    except openai.APIError:
        log.exception("AI model error")
        raise HTTPException(502, "The AI model returned an error. The terminal shows the details.")
