"""Run the Airflow DAG end to end on a small made-up handbook.
Run from the project root:  python -m orchestration.tests.run_dag

Needs Airflow and the local Postgres. Uses a temporary folder and database
(see evals/sandbox.py) and skips only the download from GitLab.
"""
import json
import os
from pathlib import Path

# The test runs in a temporary folder (evals/sandbox.py), not the project folder.
os.environ.pop("RAG_PROJECT_DIR", None)
# dag.test() reads the DAG from the configured DAG folder, so point it here.
os.environ.setdefault("AIRFLOW__CORE__DAGS_FOLDER", str(Path(__file__).resolve().parents[1] / "dags"))

from airflow.sdk import DagRunState  # noqa: E402
from airflow.utils.state import TaskInstanceState  # noqa: E402

import common  # noqa: E402
from evals.sandbox import Checks, sandbox, write_page  # noqa: E402
from ingest import chunk, collect, sync, tag  # noqa: E402
from orchestration.dags.handbook_sync import handbook_sync  # noqa: E402

SNACKS = "content/handbook/about/zebra-snacks.md"
dag = handbook_sync()


def run() -> dict[str, str]:
    """One DAG run. Returns each task's final state."""
    dr = dag.test()
    states = {ti.task_id: ti.state for ti in dr.get_task_instances()}
    states["_run"] = dr.state
    return states


def stored_text(like: str) -> int:
    with common.connect() as conn:
        return conn.execute("SELECT count(*) FROM chunks WHERE text LIKE %s", (f"%{like}%",)).fetchone()[0]


def stored_pages() -> int:
    with common.connect() as conn:
        return conn.execute("SELECT count(DISTINCT path) FROM chunks").fetchone()[0]


def main() -> None:
    check = Checks()
    sync.download = lambda: None  # no GitLab in tests
    sections = {"about": "public", "finance": "employee"}
    with sandbox(sections, {}):
        for i in range(12):
            write_page("about", f"filler-{i}", f"Page {i} is about gardening topic number {i}.")
        write_page("finance", "budget", "The finance team plans the yearly budget every spring.")
        write_page("about", "zebra-snacks", "The yearly budget for zebra snacks is 40 dollars.")

        s = run()
        check("First run succeeds", s["_run"] == DagRunState.SUCCESS)
        check("First run embeds and loads the pages", s["load_chunks"] == TaskInstanceState.SUCCESS
              and stored_pages() == 14)

        s = run()
        check("A run with no changes succeeds", s["_run"] == DagRunState.SUCCESS)
        check("...and skips the embedding step", s["load_chunks"] == TaskInstanceState.SKIPPED)
        check("...but still checks the database and audits access",
              s["check_database"] == TaskInstanceState.SUCCESS and s["audit"] == TaskInstanceState.SUCCESS)

        write_page("about", "zebra-snacks", "The yearly budget for zebra snacks is 75 dollars.")
        s = run()
        check("An edited page is loaded again", s["load_chunks"] == TaskInstanceState.SUCCESS)
        check("...and only the new text is stored", stored_text("75 dollars") > 0 and stored_text("40 dollars") == 0)

        tag.PATH_LEVELS["about/zebra-snacks"] = "manager"
        s = run()
        check("A tightened access level is applied without a page edit",
              s["load_chunks"] == TaskInstanceState.SUCCESS and s["audit"] == TaskInstanceState.SUCCESS)
        del tag.PATH_LEVELS["about/zebra-snacks"]

        real_chunk = chunk.main

        def leaky_chunk():
            """A bug that writes a finance chunk as public."""
            real_chunk()
            rows = [json.loads(line) for line in chunk.OUTPUT.read_text(encoding="utf-8").splitlines()]
            for row in rows:
                if "finance" in row["path"]:
                    row["access_level"] = "public"
            chunk.OUTPUT.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")

        chunk.main = leaky_chunk
        write_page("finance", "budget", "The finance team plans the yearly budget every autumn now.")
        s = run()
        chunk.main = real_chunk
        check("A chunk file with a wrong access level fails its check",
              s["check_chunks"] == TaskInstanceState.FAILED and s["load_chunks"] != TaskInstanceState.SUCCESS)
        check("...and the old, correctly labelled text stays in the database",
              stored_text("every spring") > 0 and stored_text("every autumn") == 0)

        (collect.HANDBOOK_REPO / SNACKS).unlink()
        write_page("brand-new-section", "surprise", "A page in a section that has no access level yet.")
        s = run()
        check("A section with no access level fails the run", s["_run"] == DagRunState.FAILED
              and s["tag_pages"] == TaskInstanceState.FAILED)
        check("...without retries or loading anything", s["load_chunks"] not in (TaskInstanceState.SUCCESS,))
        check("...but the deleted page is already gone", stored_pages() == 13)
        (collect.CONTENT_DIR / "brand-new-section" / "surprise.md").unlink()

        for i in range(6):
            (collect.CONTENT_DIR / "about" / f"filler-{i}.md").unlink()
        s = run()
        check("Losing almost half the pages at once stops the run",
              s["remove_deleted"] == TaskInstanceState.FAILED and stored_pages() == 13)
    check.finish()


if __name__ == "__main__":
    main()
