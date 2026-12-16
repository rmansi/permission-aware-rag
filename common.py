"""Settings shared by the data pipeline and the API."""
import os

import psycopg
from dotenv import load_dotenv
from fastembed import TextEmbedding
from pgvector.psycopg import register_vector

load_dotenv()  # read settings and keys from the .env file

# The default matches the local Docker database. Set DATABASE_URL to use another one.
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://postgres:dev@127.0.0.1:5432/postgres")

# Pages and questions must use the same model, so it is set only here.
EMBED_MODEL = "BAAI/bge-small-en-v1.5"
EMBED_DIM = 384

# Lowest to highest. Each role also sees every level before its own.
LEVELS = ["public", "employee", "manager"]


def allowed_levels(role: str) -> list[str]:
    """Every access level this role may read. Unknown roles are an error."""
    if role not in LEVELS:
        raise ValueError(f"Unknown role '{role}'. Choose from {LEVELS}.")
    return LEVELS[: LEVELS.index(role) + 1]


def connect() -> psycopg.Connection:
    conn = psycopg.connect(DATABASE_URL, connect_timeout=10)
    conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
    conn.commit()
    register_vector(conn)
    return conn


def load_model() -> TextEmbedding:
    return TextEmbedding(EMBED_MODEL)
