"""The web app: a chat page and the /ask endpoint behind it.
Run from the project root:  python -m uvicorn api.main:app
Then open http://127.0.0.1:8000
"""
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

import openai
import psycopg
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from api.answer import SetupError, answer
from common import connect, load_model

PAGE = Path(__file__).parent.parent / "web" / "index.html"
log = logging.getLogger("uvicorn.error")
state = {}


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
    return FileResponse(PAGE)


@app.post("/ask")
def ask(body: Question) -> dict:
    try:
        with connect() as conn:
            return answer(conn, state["model"], body.question, body.role)
    except SetupError as error:
        raise HTTPException(500, str(error))
    except psycopg.OperationalError:
        log.exception("Database error")
        raise HTTPException(503, "Can't reach the database. Is the ragdb container running?")
    except openai.RateLimitError:
        raise HTTPException(429, "The AI model's usage limit was reached. Wait a minute and try again.")
    except openai.APITimeoutError:
        raise HTTPException(504, "The AI model took too long to answer. Try again.")
    except openai.InternalServerError:
        raise HTTPException(503, "The AI model is busy right now. Wait a minute and try again.")
    except openai.APIError:
        log.exception("AI model error")
        raise HTTPException(502, "The AI model returned an error. The terminal shows the details.")
