# RepoLens

**Chat with any public GitHub repository.** Paste a repo URL, let RepoLens index it, then ask questions in plain English: what it does, how it is structured, where the bugs might be.

![RepoLens UI](docs/screenshot.png)

## How it works

```
                 ┌──────────────────────┐
                 │  Next.js 16 frontend │   (Vercel)
                 └──────────┬───────────┘
                            │ REST + streamed text
                 ┌──────────▼───────────┐
                 │   FastAPI backend    │   (Render)
                 └─┬──────┬──────┬────┬─┘
        embeddings │      │      │    │ LLM calls
          ┌────────▼┐ ┌───▼───┐ ┌▼────▼──┐ ┌───────────┐
          │Pinecone │ │ Neon  │ │ Neo4j  │ │  Gemini   │
          │ vectors │ │ Postg.│ │ graph  │ │ embed+LLM │
          └─────────┘ └───────┘ └────────┘ └───────────┘
```

**Indexing** (`POST /api/ingest`): shallow-clone the repo, filter out binaries, lockfiles and build folders, embed each file with Gemini (768 dimensions), then store vectors in Pinecone (one namespace per workspace), file metadata in Neon Postgres, and a repository → file graph in Neo4j.

**Asking** (`POST /api/search/stream`): a LangGraph workflow streams its progress back as it runs:

1. **Classifier** decides whether the question is about code, architecture, documentation or bugs.
2. **Retrieval** finds the most relevant files for the workspace in Pinecone and looks up their metadata in Postgres.
3. **Specialist agent** does the analysis. The code, documentation and bug-hunter agents call Gemini. The graph agent pulls related files from Neo4j.
4. **Synthesizer** streams the final answer.

If Gemini's quota runs out, the agents fall back to a plain answer built from the retrieved context instead of failing.

## Tech stack

| Layer | Tech |
|---|---|
| Frontend | Next.js 16 (Turbopack), React 19, Tailwind CSS 4, react-markdown |
| Backend | Python 3.11, FastAPI, Uvicorn, LangGraph, SQLAlchemy, GitPython |
| AI | Google Gemini (`gemini-2.5-flash` for chat, `gemini-embedding-2` for embeddings) |
| Data | Pinecone (vectors), Neon Postgres (metadata), Neo4j Aura (graph) |

## Project structure

```
codeintelligence/apps/
  ai-backend/    FastAPI service
    main.py           API routes, CORS, startup (creates DB tables)
    agent_engine.py   LangGraph multi-agent workflow + streaming
    context_engine.py cross-database retrieval helpers
    search_engine.py  embeds a query and searches Pinecone
    cloner.py         clones repos and filters indexable files
    *_client.py       Gemini, Pinecone, Neo4j and Postgres clients
    dns_fallback.py   retries failed DNS lookups via public DNS
  web/           Next.js UI (app/page.js, src/services/codeIntelApi.js)
scripts/         cross-platform dev and setup helpers
render.yaml      Render blueprint for the backend
```

## Run locally

**You need:** Node 20+, Python 3.11, git, and free accounts for [Gemini](https://aistudio.google.com/apikey), [Neon](https://neon.tech), [Pinecone](https://app.pinecone.io) and [Neo4j Aura](https://neo4j.com/cloud/aura-free/).

```bash
npm install                 # frontend and root tooling
npm run setup:backend       # creates the Python venv and installs requirements
```

Copy `codeintelligence/apps/ai-backend/.env.example` to `.env` (or `.env.local`) in the same folder and fill it in:

| Variable | Where to get it |
|---|---|
| `GEMINI_API_KEY` | Google AI Studio |
| `DATABASE_URL` | Neon → Connect (any `postgres://` or `postgresql://` string works) |
| `PINECONE_API_KEY` | Pinecone → API Keys. The index is created automatically on first ingest |
| `NEO4J_URI`, `NEO4J_USER`, `NEO4J_PASSWORD` | Neo4j Aura credentials file |
| `PRODUCTION_FRONTEND_URL` | Only for deployment: your Vercel URL, comma-separated if several |

Optional: `PINECONE_INDEX_NAME` (default `code-segments`), `PINECONE_CLOUD` (`aws`) and `PINECONE_REGION` (`us-east-1`).

Start everything:

```bash
npm run dev
```

- Frontend: http://localhost:3000
- Backend: http://127.0.0.1:8001 (health check at `/api/health`, interactive docs at `/docs`)

Then enter a workspace ID and a public GitHub URL, click **Index Repository**, and ask away. A small repo such as `https://github.com/octocat/Spoon-Knife` is a good first test.

To point the frontend at a different backend, set `NEXT_PUBLIC_API_URL` in `codeintelligence/apps/web/.env.local`.

## API

| Method | Path | Body | Purpose |
|---|---|---|---|
| GET | `/api/health` | | Liveness check |
| POST | `/api/ingest` | `{repository_url, repository_id}` | Clone, embed and index a repo (re-indexing replaces the old data) |
| POST | `/api/search/stream` | `{query, repository_id}` | Streamed multi-agent answer |
| POST | `/api/search` | `{query, repository_id}` | Same, non-streaming: `{answer}` |

## Deploy

**Backend on Render:** create a Blueprint from this repo (it reads `render.yaml`), or a Web Service with root directory `codeintelligence/apps/ai-backend`, build `pip install -r requirements.txt`, start `uvicorn main:app --host 0.0.0.0 --port $PORT` and health check `/api/health`. Add the environment variables above.

**Frontend on Vercel:** import the repo with root directory `codeintelligence/apps/web` and set `NEXT_PUBLIC_API_URL` to your Render URL. Redeploy after changing it, since the value is baked in at build time.

Render's free tier sleeps when idle, so the first request can take 30-60 seconds.

## Limits to know about

- Only **public** repositories are supported.
- Each file gets **one** embedding (its first 8,000 characters), and answers use the **top 2** matching files. Questions about a specific function inside a big file may miss detail.
- Indexing waits about 5 seconds per file to respect Gemini's free-tier quota, so large repos take a while. It runs as a single long request.
- The Neo4j graph currently holds repository and file nodes only (it does not parse imports or calls yet).

## Troubleshooting

- **Port 8000 is in use** (Docker Desktop uses it): that is why the backend runs on 8001.
- **"Failed to fetch" in the browser:** the backend is down, or an old backend process still holds port 8001. Check `netstat -ano | findstr :8001` and end stale `python.exe` processes. When stopping `npm run dev`, press `Y` at "Terminate batch job".
- **Database hostnames do not resolve** (some routers and ISPs refuse certain cloud hostnames): the backend retries through Google and Cloudflare DNS automatically (`dns_fallback.py`), with no system changes needed.
- **Neo4j "Unable to retrieve routing information":** usually a missing certificate authority on Windows. The backend already uses the `certifi` bundle. Also check that your Aura instance is running, since free instances pause when idle.
