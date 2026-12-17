# Airflow pipeline

The daily handbook update (`python -m ingest.sync`) as an Airflow 3 DAG, `handbook_sync`.

```
download -> collect -> remove_deleted -> tag_pages -> chunk_pages -> check_chunks
         -> needs_load -> load_chunks -> check_database -> audit
```

| Task | What it does | If it fails |
|---|---|---|
| `download` | Fetches the newest handbook from GitLab | Retries 3 times with growing waits; the database is untouched |
| `collect` | Reads every page and reports pages added, edited and deleted | |
| `remove_deleted` | Deletes pages that are gone, before anything else | Stops if more than 20% of pages would disappear at once (a broken download looks like a mass deletion) |
| `tag_pages` | Gives every page an access level | Stops on a section with no level or a rule that matches nothing |
| `chunk_pages` | Splits pages into chunks | |
| `check_chunks` | Every chunk has the fields it needs, a known level, *the level the rules give it today*, a unique ID and a sensible length | Stops before the database is touched |
| `needs_load` | Compares the chunk file with the database | Nothing to do: skips `load_chunks` only |
| `load_chunks` | Embeds new or changed chunks and updates the database. Publishes the `handbook_chunks` asset | |
| `check_database` | The database matches the chunk file exactly, every chunk has a 384-dimension embedding | Runs even when loading was skipped |
| `audit` | Every stored page has the right level, and the row-level lock hides it from lower roles | Runs even when loading was skipped |

Data errors raise `AirflowFailException`, so Airflow doesn't retry them: running a broken update three times doesn't help. The pipeline code itself lives in `ingest/` and is shared with the command-line version; the DAG only orders the steps, and `checks.py` holds the checks.

## Run it

```
docker compose -f orchestration/docker-compose.yml up --build
```

Open http://localhost:8080, turn on `handbook_sync`, and press Trigger. This starts:

- a pgvector database on port 5433, which holds the search data and, in a separate database, Airflow's own records
- Airflow (`airflow standalone`, LocalExecutor) with this repository mounted at `/opt/project`

The first run downloads the whole handbook and embeds about 44,000 chunks, which takes about an hour on a laptop. Later runs only embed what changed. Tasks share files in `data/`, so they run on one machine.

To update another database, such as the one the app uses, set `DATABASE_URL` for the `airflow` service in `docker-compose.yml`.

## Test it

```
pip install "apache-airflow==3.4.1" --constraint https://raw.githubusercontent.com/apache/airflow/constraints-3.4.1/constraints-3.11.txt
pip install -r requirements.txt
airflow db migrate
python -m orchestration.tests.run_dag
```

This runs the real DAG seven times on a small made-up handbook in a temporary database (see `evals/sandbox.py`), and only replaces the download:

```
PASS  First run succeeds
PASS  First run embeds and loads the pages
PASS  A run with no changes succeeds
PASS  ...and skips the embedding step
PASS  ...but still checks the database and audits access
PASS  An edited page is loaded again
PASS  ...and only the new text is stored
PASS  A tightened access level is applied without a page edit
PASS  A chunk file with a wrong access level fails its check
PASS  ...and the old, correctly labelled text stays in the database
PASS  A section with no access level fails the run
PASS  ...without retries or loading anything
PASS  ...but the deleted page is already gone
PASS  Losing almost half the pages at once stops the run
```

The `Airflow pipeline` GitHub workflow runs the same test on every change to the pipeline.
