"""Airflow version of the daily handbook update (ingest/sync.py).

The same pipeline steps, split into tasks so each one can be retried,
watched and skipped on its own:

    download -> collect -> remove_deleted -> tag -> chunk -> check_chunks
             -> needs_load? -> load -> check_database -> audit

* download retries with backoff: a network hiccup shouldn't fail the day.
* Data problems (a section with no access level, a mass deletion, a failed
  check) fail at once with no retries, before the database is touched.
* needs_load skips the slow embedding step when nothing changed, but the
  database check and the access audit still run every day.
* load publishes the `handbook_chunks` asset, so other DAGs can run when the
  search index changes.

Tasks share files in the project's data/ folder, so run them on one machine
(LocalExecutor or `airflow standalone`), as the docker-compose setup does.
"""
import contextlib
import io
import os
import sys
from datetime import timedelta
from pathlib import Path

import pendulum
from airflow.sdk import Asset, dag, task, TriggerRule
from airflow.sdk.exceptions import AirflowFailException

PROJECT = Path(os.getenv("RAG_PROJECT_DIR", Path(__file__).resolve().parents[2]))
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

HANDBOOK_CHUNKS = Asset(name="handbook_chunks", uri="postgres://rag-db:5432/postgres/public/chunks")


@contextlib.contextmanager
def step(name: str):
    """Run a pipeline step from the project folder. The steps stop with
    SystemExit on bad data; turn that into a failure Airflow won't retry."""
    home = Path.cwd()
    if os.getenv("RAG_PROJECT_DIR"):
        os.chdir(PROJECT)
    try:
        yield
    except SystemExit as error:
        raise AirflowFailException(f"{name} stopped: {error}") from None
    finally:
        os.chdir(home)


def quiet(fn) -> str:
    """Run a step and return what it printed, so it ends up in the task log once."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        fn()
    print(out.getvalue())
    return out.getvalue()


@dag(
    dag_id="handbook_sync",
    description="Keep the permission-aware RAG index in step with the GitLab handbook",
    schedule="23 10 * * *",  # 10:23 UTC, same as the GitHub Actions job
    start_date=pendulum.datetime(2026, 12, 1, tz="UTC"),
    catchup=False,
    max_active_runs=1,
    dagrun_timeout=timedelta(hours=2),
    default_args={"retries": 0, "execution_timeout": timedelta(minutes=30)},
    tags=["rag", "ingest"],
    doc_md=__doc__,
)
def handbook_sync():
    @task(retries=3, retry_delay=timedelta(minutes=2), retry_exponential_backoff=True)
    def download() -> None:
        from ingest import sync

        with step("download"):
            sync.download()

    @task
    def collect() -> dict:
        from ingest import collect, sync

        with step("collect"):
            before = sync.page_hashes()
            quiet(collect.main)
            after = sync.page_hashes()
        changes = {
            "pages": len(after),
            "added": len(after.keys() - before.keys()),
            "edited": sum(after[p] != before[p] for p in after.keys() & before.keys()),
            "deleted": len(before.keys() - after.keys()),
            "first_run": not before,
        }
        print(changes)
        return changes

    @task
    def remove_deleted(changes: dict) -> int:
        """Deleted pages go first, so they disappear even if a later step stops."""
        from common import connect
        from ingest import load, sync

        with step("remove_deleted"), connect() as conn:
            load.prepare_database(conn)
            removed = load.remove_deleted_pages(conn, set(sync.page_hashes()))
        print(f"Deleted pages removed from the database: {removed}")
        return removed

    @task
    def tag_pages(_removed: int) -> None:
        from ingest import tag

        with step("tag"):
            quiet(tag.main)

    @task
    def chunk_pages() -> None:
        from ingest import chunk

        with step("chunk"):
            quiet(chunk.main)

    @task
    def check_chunks() -> dict:
        from orchestration.checks import check_chunks_file

        with step("check_chunks"):
            problems, stats = check_chunks_file()
        print(stats)
        if problems:
            raise AirflowFailException("chunks.jsonl failed its checks: " + "; ".join(problems))
        return stats

    @task.short_circuit(ignore_downstream_trigger_rules=False)
    def needs_load(_stats: dict) -> bool:
        from common import connect
        from orchestration.checks import needs_load as diff

        with step("needs_load"), connect() as conn:
            todo = diff(conn)
        print(todo)
        return any(todo.values())

    @task(outlets=[HANDBOOK_CHUNKS])
    def load_chunks() -> None:
        from ingest import load

        with step("load"):
            load.main()

    @task(trigger_rule=TriggerRule.NONE_FAILED)
    def check_database() -> dict:
        from common import connect
        from orchestration.checks import check_database as check

        with step("check_database"), connect() as conn:
            problems, stats = check(conn)
        print(stats)
        if problems:
            raise AirflowFailException("the database failed its checks: " + "; ".join(problems))
        return stats

    @task(trigger_rule=TriggerRule.NONE_FAILED)
    def audit() -> None:
        """Every stored page has the level the rules give it, and the database
        lock hides each page from roles below its level."""
        from evals import audit as access_audit

        with step("audit"):
            access_audit.main()

    changes = collect()
    removed = remove_deleted(changes)
    download() >> changes
    tagged = tag_pages(removed)
    chunked = chunk_pages()
    tagged >> chunked
    stats = check_chunks()
    chunked >> stats
    gate = needs_load(stats)
    loaded = load_chunks()
    db = check_database()
    gate >> loaded >> db >> audit()


handbook_sync()
