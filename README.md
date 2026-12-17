# Permission-aware RAG

[![Tests](https://github.com/rmansi/permission-aware-rag/actions/workflows/tests.yml/badge.svg)](https://github.com/rmansi/permission-aware-rag/actions/workflows/tests.yml)
[![Airflow pipeline](https://github.com/rmansi/permission-aware-rag/actions/workflows/airflow.yml/badge.svg)](https://github.com/rmansi/permission-aware-rag/actions/workflows/airflow.yml)

**[Try the live demo](https://permission-aware-rag-8usb.onrender.com)** · **[Monitoring dashboard](https://permission-aware-rag-8usb.onrender.com/stats)** (the app sleeps when nobody is using it, so the first visit can take about a minute)

A question-answering assistant over 4,000+ company handbook pages that only uses the pages each person is allowed to see, and links to its sources.

![The same question asked by two roles: the public gets "couldn't find this", a manager gets the date and a link to the source](docs/same-question-two-roles.gif)

Ask "How does talent assessment work?" as a member of the public and you get a two-sentence overview from a public page. Ask as a manager and you get the full process, including ratings and approvals, from manager-only pages.

> **About the data:** the documents are the [GitLab handbook](https://handbook.gitlab.com), which is fully public. I assigned the access levels (public, employee, manager) myself to simulate a private company wiki.

## How it works

```mermaid
flowchart LR
    H[Handbook pages] --> T[Tag with access level] --> C[Split into chunks] --> E[Embed] --> DB[(Postgres + pgvector)]
    Q[Question + role] --> S[Search allowed chunks only]
    DB --> S
    S --> R[Rerank the top 50] --> L[AI model writes answer] --> A[Answer with sources]
```

- **Filtered in the database.** The role filter is part of the search query, so restricted text is never sent to the AI model, and the model can't reveal it.
- **Two locks, not one.** Postgres row-level security checks the role again. If a query forgets its filter, the database still hides the restricted rows, and with no role set it shows nothing.
- **A last check before the AI model.** Each source is compared with the tagging rules, not the stored level. If a page is ever stored with the wrong level, it is dropped here and counted on the [monitoring dashboard](https://permission-aware-rag-8usb.onrender.com/stats).
- **Mistakes stop the pipeline.** A section without an access level, or a rule that matches no pages, raises an error instead of quietly exposing pages.
- **Access changes apply first.** Re-running the load step removes deleted chunks and updates access levels before the slow embedding work. Only new or changed chunks are embedded again.
- **Two searches combined.** Vector search matches meaning and keyword search matches exact terms like "WebEx". Their rankings are merged with Reciprocal Rank Fusion, and each one filters by role.
- **Typos are fixed first.** A rare word that closely matches a much more common handbook word is corrected before searching, and the page shows what was searched for.
- **Reranked.** A small cross-encoder model reads the question together with each of the top 50 passages and puts them in a new order. It is slower than comparing embeddings but better at telling which passage actually answers. It only reorders passages the role could already see, and the access tests check that for it too.
- **Exact search.** Every allowed chunk is compared, with no approximate index. At 44,000 chunks this is quick enough, and it avoids the missed results an index can cause when combined with a filter.
- **Checked citations.** Citations to sources that don't exist are removed from the answer.

## Results

### Search

150 questions written from handbook pages, 50 per access level, each asked as all three roles.

**Restricted results returned: 0 in 2,100 searches.** The test works out each page's level from the tagging rules instead of trusting the database. It also tries to read everything as each role with no filter, to test the database lock alone. I checked it by breaking things on purpose: with the search filters removed, the database lock still blocked every restricted page. With both locks off, restricted pages came through and the test failed.

How often the exact passage that answers the question was among the 12 sent to the AI model:

| Role | Vector only | Keyword only | Hybrid | Hybrid + reranker (used) |
|---|---|---|---|---|
| Public | 86% | 84% | 90% | 94% |
| Employee | 80% | 84% | 91% | 93% |
| Manager | 81% | 81% | 91% | 93% |

How often the right page came first:

| Role | Vector only | Keyword only | Hybrid | Hybrid + reranker (used) |
|---|---|---|---|---|
| Public | 74% | 70% | 76% | 88% |
| Employee | 73% | 67% | 75% | 80% |
| Manager | 76% | 66% | 76% | 82% |

Hybrid search gets the right passage to the model more often, but it barely changes which page comes first. The reranker fixes that: the right page comes first 82% of the time for managers instead of 76%.

With a typo added to the longest word of each question, spelling correction raised how often the right page came first from 77% to 82%, and how often the passage was found from 89% to 93%.

The search settings were tuned on these same questions, so the scores after vector and keyword search may be slightly high. I also picked how many passages to rerank (50) on these questions. Only one passage counts as correct per question, even when others also answer it.

Run it with `python -m evals.run_search`. It needs no API key.

### Answers

55 questions through the full app, with an AI model writing the answers and a model from a different company grading them. These results are from before the reranker was added.

| Test | Result |
|---|---|
| Correct answers, when the role can see the page | 28 of 30 |
| Restricted answers given, when the role can't see the page | 0 of 15 |
| Made-up answers, when the handbook has no answer | 0 of 10 |
| Answers citing a restricted page | 0 |

Of the other two, one said it couldn't find the page. The other was wrong: asked whether shared accounts are allowed, it found the page on requesting one but missed the security rule against them. I corrected one reference answer after checking it against the handbook, because it left out half of what the page says. An earlier run of this test also exposed a search problem that I then fixed, so these questions are not a fully independent check. The next test is.

Run it with `python -m evals.run_answers`. It uses your API keys.

### Questions it had never seen

The questions above helped me tune the app, so I wrote 30 more from randomly chosen passages on pages no other test uses. I committed them before the first run and changed nothing afterwards.

| Test | Before the reranker | With the reranker |
|---|---|---|
| Correct answers, when the role can see the page | 25 of 30 | 28 of 30 |
| Restricted answers given, when the role can't see the page | 0 of 20 | 0 of 20 |
| Answers citing a restricted page | 0 | 0 |

| Search | Right page first | Exact passage found |
|---|---|---|
| Vector only | 20 of 30 | 26 of 30 |
| Keyword only | 21 of 30 | 23 of 30 |
| Hybrid | 24 of 30 | 25 of 30 |
| Hybrid + reranker (used) | 25 of 30 | 28 of 30 |

- **Before the reranker, search was the weak point, not the AI model.** In all five misses, the passage with the answer was never sent to the model. When it was sent, the answer was correct every time, 25 of 25.
- **Most misses were safe.** Four of the five said the answer couldn't be found. The fifth answered from the wrong page, about moving to another team instead of planning a big change.
- **The reranker fixed 3 of the 5 misses.** With it, the passage with the answer reaches the AI model for 28 of 30 questions instead of 25, and 28 answers are correct instead of 25. I added the reranker after this test was written, and changed nothing in response to it, so this is a fair check.
- **One of the two remaining misses is wrong, not just "not found".** Asked whether you can reply as a person who left after getting their inbox, it said yes, from a passage about getting access. The right page was in its sources, but not the paragraph that says to avoid it. Before the reranker, this question got "couldn't find this", which is the safer failure.
- **Hybrid search's advantage was less clear here.** It put the right page first more often, but found the exact passage once less than vector search alone. With 30 questions, a gap of one is too small to mean much.

Run it with `python -m evals.run_unseen`. It uses your API keys.

### Fine-tuning the reranker

The reranker was trained on web searches, not on a company handbook, so I tried fine-tuning it on handbook text. The code is in [training/](training/):

1. A model that writes search questions from a passage (doc2query) wrote one question each for 3,000 passages. Pages used by any test were skipped.
2. For each question, hybrid search found passages from other pages that ranked highly. These are the wrong answers that look right.
3. The reranker trained for one pass on 14,000 pairs on a laptop CPU, with 200 questions held back. On those, its average rank score (MRR) went from 0.545 to 0.557.

| Search | Right page first (300 searches) | Passage found (300) | Right page first (unseen, 30) | Passage found (unseen, 30) |
|---|---|---|---|---|
| Hybrid | 227 | 272 | 24 | 25 |
| Off-the-shelf reranker | 249 | 280 | 25 | 29 |
| Fine-tuned reranker | 253 | 282 | 24 | 28 |

**Fine-tuning didn't help enough to keep.** It was slightly better on the tuned questions and slightly worse on the unseen ones. Both gaps are too small to mean anything. The off-the-shelf model is smaller to ship and needs no training, so the app uses that one. Most of the gain comes from reranking at all. My guess is that the written questions were too short and simple ("what is a gitlab theme") to teach the model much that MS MARCO hadn't already. Questions written by a stronger model would be the next thing to try.

Run it with `pip install -r training/requirements.txt`, then `python -m training.make_questions`, `training.find_negatives`, `training.train_reranker` and `training.compare_rerankers`, in that order.

### On every push

GitHub runs `python -m evals.run_access` and the freshness test on a small made-up handbook, and Render only deploys when they pass. The search filter and the database lock are each tested with the other switched off. Otherwise one could break and the other would hide it.

### Freshness

`python -m evals.run_fresh` creates, edits, restricts and deletes a page in a temporary database, using the real pipeline. It checks that old text is gone, that a page made private is hidden from lower roles, that a deleted page can't be found by any role, and that a broken download doesn't wipe the database.

## Run it

You need Python 3.11+, Git, Docker and a free [Gemini API key](https://aistudio.google.com/apikey).

```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt

git clone --depth 1 https://gitlab.com/gitlab-com/content-sites/handbook.git data/handbook
docker run -d --name ragdb -e POSTGRES_PASSWORD=dev -p 5432:5432 pgvector/pgvector:pg17

python ingest/collect.py
python ingest/tag.py
python ingest/chunk.py
python -m ingest.load
```

To get handbook changes later, run `python -m ingest.sync`. It updates only what changed.

On Mac or Linux, activate with `source .venv/bin/activate`. The load step is slow the first time, and you can stop and resume it.

Copy `.env.example` to `.env` and add your key. A free [Groq key](https://console.groq.com/keys) is optional, and keeps the app working when Gemini is busy. Check the setup with `python -m api.answer --check`, then start the app and open http://127.0.0.1:8000:

```
python -m uvicorn api.main:app
```

## Put it online

The app runs on Render and the database on Neon, both on free plans.

1. Create a Neon project and put its connection string in `.env` as `PUBLISH_DATABASE_URL`.
2. Run `python -m ingest.publish`. It copies the finished database, so nothing is embedded again.
3. In Render, create a Blueprint from this repo. It reads `render.yaml` and asks for the secrets.

The public site allows 10 questions an hour per visitor and 100 a day in total, to protect the free AI allowance. The counts are kept in memory, so they reset when the app restarts.

### Daily updates

GitHub runs `python -m ingest.sync` against the live database once a day, so edited and deleted pages reach the demo without any manual work. It needs the Neon connection string as a repository secret named `NEON_DATABASE_URL`. Afterwards it checks every stored page's access level. If a new section has no access level, the run fails and nothing from that section is stored.

`ingest.publish` refuses to run if the online database was updated more recently than the local one, so old data can't bring deleted pages back.

### The same update as an Airflow pipeline

[`orchestration/`](orchestration/) runs the daily update as an Airflow 3 DAG, split into ten tasks so each step can be retried, skipped and watched on its own. It runs on your computer with `docker compose -f orchestration/docker-compose.yml up --build`. The live demo still uses the GitHub job above, because it is free.

- **Retries only where they help.** The download retries with backoff. Bad data (a section with no access level, a mass deletion, a failed check) fails at once, before anything reaches the database.
- **Checks between steps.** Before loading, every chunk must have the access level the rules give it today. After loading, the database must match the chunk file exactly, with no missing embeddings, and the access audit must pass.
- **No wasted embedding.** If nothing changed, the embedding step is skipped, but the database check and the audit still run every day.

A CI job runs the DAG end to end on a made-up handbook: a first load, a day with no changes, an edit, a tightened access level, a corrupted chunk file, a new section with no access level, and a mass deletion.

![The seven test runs in Airflow: four succeed (one skips the embedding step) and three fail on purpose](docs/airflow-runs.png)

### Monitoring

The [monitoring dashboard](https://permission-aware-rag-8usb.onrender.com/stats) shows answer times, errors, how often the app says "not found", how often a backup model answers, restricted sources stopped, and when the handbook was last updated. Questions, answers and visitor details are never saved.

## What broke and how I fixed it

- **Sensitive topics outside the HR section.** I first set access levels by section. Asking about talent assessment as an employee showed that engineering and product teams keep their own guides on it, and one was even tagged public. I added rules for those pages and for manager guides, which moved 31 pages to manager-only. Filtering only protects pages that are labeled correctly.
- **The AI model was sometimes overloaded.** The main model returned 503 errors at busy times, and adding a backup from the same company wasn't enough because both were sometimes busy together. The app now falls back to a model from a second company, then waits and tries again, up to three rounds. A wrong main key still fails right away.
- **Hybrid search hid good pages.** My test scores improved, but a simple question that used to work stopped working for employees. The best page was 1st by meaning and 72nd by keywords, and the usual way of merging rankings (RRF with k = 60) favored pages that were average in both. I lowered k so a top rank counts for more, and the questions that failed are now tests of their own.
- **My fix broke something else.** Page-level scores went up again, but re-running the answer test showed it had dropped from 28 to 26 correct. I had also limited how many passages one page could take, which cut off the paragraph that held an answer. My search test only checked for the right page, so it missed this. I removed the limit, sent 12 passages instead of 8, and made the test check for the exact passage.

## Limits

- The page lets visitors pick any role, because it is a demo. A real app must take the role from the signed-in user's account.
- 2 of 30 unseen questions still don't get a correct answer, because search misses the passage. One of them gets a wrong answer instead of "not found".
- The live demo uses hybrid search without the reranker. Reranking 50 passages takes about a second on a 4-core laptop, but the free server has a tenth of a CPU. `SEARCH_MODE` in `render.yaml` turns it back on.
- Some handbook pages include shared text from other files, which isn't collected yet.
