# Permission-aware RAG

A question-answering assistant over 4,000+ company handbook pages that only uses the pages each person is allowed to see, and links to its sources.

Ask "How does talent assessment work?" as a member of the public and you get a two-sentence overview from a public page. Ask as a manager and you get the full process, including ratings and approvals, from manager-only pages.

> **About the data:** the documents are the [GitLab handbook](https://handbook.gitlab.com), which is fully public. I assigned the access levels (public, employee, manager) myself to simulate a private company wiki.

## How it works

```mermaid
flowchart LR
    H[Handbook pages] --> T[Tag with access level] --> C[Split into chunks] --> E[Embed] --> DB[(Postgres + pgvector)]
    Q[Question + role] --> S[Search allowed chunks only]
    DB --> S
    S --> L[AI model writes answer] --> A[Answer with sources]
```

- **Filtered in the database.** The role filter is part of the search query, so restricted text is never sent to the AI model, and the model can't reveal it.
- **Mistakes stop the pipeline.** A section without an access level, or a rule that matches no pages, raises an error instead of quietly exposing pages.
- **Access changes apply first.** Re-running the load step removes deleted chunks and updates access levels before the slow embedding work. Only new or changed chunks are embedded again.
- **Exact search.** Every allowed chunk is compared, with no approximate index. At 44,000 chunks this is quick enough, and it avoids the missed results an index can cause when combined with a filter.
- **Checked citations.** Citations to sources that don't exist are removed from the answer.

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

On Mac or Linux, activate with `source .venv/bin/activate`. The load step is slow the first time, and you can stop and resume it.

Copy `.env.example` to `.env` and add your key. A free [Groq key](https://console.groq.com/keys) is optional, and keeps the app working when Gemini is busy. Check the setup with `python -m api.answer --check`, then start the app and open http://127.0.0.1:8000:

```
python -m uvicorn api.main:app
```

## What broke and how I fixed it

- **Sensitive topics outside the HR section.** I first set access levels by section. Asking about talent assessment as an employee showed that engineering and product teams keep their own guides on it, and one was even tagged public. I added rules for those pages and for manager guides, which moved 31 pages to manager-only. Filtering only protects pages that are labeled correctly.
- **The AI model was sometimes overloaded.** The main model returned 503 errors at busy times, and adding a backup from the same company wasn't enough because both were sometimes busy together. The app now falls back to a model from a second company, then waits and tries again, up to three rounds. A wrong main key still fails right away.

## Limits

- The page lets visitors pick any role, because it is a demo. A real app must take the role from the signed-in user's account.
- Some handbook pages include shared text from other files, which isn't collected yet.

## Next

- [ ] Test set measuring leaks, retrieval quality and answer quality, run on every change
- [ ] Automatic sync for edited and deleted pages
- [ ] Keyword search alongside vector search, and reranking
- [ ] Monitoring dashboard
- [ ] Public deployment
