# RepoLens

**Chat with any public GitHub repository.** Create an account, add a repo URL, watch it index, then ask questions. Answers cite the exact files and line ranges they came from.

![RepoLens landing page](docs/landing.jpg)

![RepoLens workspace answering a question with cited sources](docs/workspace.jpg)

## What it does

- **Landing page and accounts.** A scroll-driven Three.js landing page leads to sign-up, then to your private library of indexed repositories.
- **Queued indexing with live status.** Adding a repo queues a job; the UI shows the stage (queued, cloning, filtering, embedding with a progress bar, indexing).
- **Hybrid retrieval.** Files are split into line-aware chunks, embedded in batches, searched in Pinecone, then reranked with a free lexical score (matches in file paths and symbol names count extra).
- **A cheap, useful answer flow.** A LangGraph pipeline classifies the question locally, retrieves, follows import edges in Neo4j, builds a context template for the question type, and makes **one** model call.
- **Fails soft.** Retries with exponential backoff, a lighter fallback model, then an answer assembled from retrieved code and a stored repo overview, with a plain-language notice.
- **Guarded by design.** Input validation, secret filtering, per-user and global rate limits, per-user data isolation.

## Architecture

```
Next.js (Vercel)  --REST + NDJSON stream-->  FastAPI (Render)
                                               |-- Postgres (Neon): users, repos, job queue, rate-limit buckets
                                               |-- Pinecone: one namespace per repository
                                               |-- Neo4j: Repository -> File, File -[:IMPORTS]-> File
                                               '-- Gemini: batched embeddings + one answer call per question
```

**Indexing** (`POST /api/ingest` returns `202` and a job): a worker thread claims the job from Postgres (`FOR UPDATE SKIP LOCKED`), shallow-clones over https, keeps only safe text files, chunks them, embeds in batches (one API request per 32 chunks), then writes vectors, a deterministic overview, file rows and the import graph. A heartbeat lets a crashed worker's job be re-queued. If the embedding quota runs out midway, the repo is indexed partially and says so.

**Asking** (`POST /api/search/stream`): `classify -> retrieve -> expand -> {code | architecture | docs | bugs} context -> assemble -> generate`. Only `generate` costs tokens, and identical questions are answered from a cache.

## Run locally

**You need:** Node 20+, Python 3.11, git, and free accounts for [Gemini](https://aistudio.google.com/apikey), [Neon](https://neon.tech), [Pinecone](https://app.pinecone.io) and [Neo4j Aura](https://neo4j.com/cloud/aura-free/).

```bash
npm install
npm run setup:backend     # creates the Python venv and installs requirements (including test tools)
```

Copy `codeintelligence/apps/ai-backend/.env.example` to `.env.local` in the same folder and fill it in. `JWT_SECRET` may stay empty locally (an insecure dev default is used); set it in production.

```bash
npm run dev
```

- App: http://localhost:3000
- API: http://127.0.0.1:8001 (`/api/health`, interactive docs at `/docs`)

Then sign up, add `https://github.com/octocat/Spoon-Knife`, wait for the status to reach done, and ask a question. Tables and columns are created or patched automatically on startup.

## Testing without spending API quota

`npm run test:backend` runs 70+ tests entirely offline: SQLite for Postgres, in-memory fakes for Pinecone and Neo4j, and a **local fake Gemini** (`devtools/ai_proxy.py`) in place of the real API.

The proxy can also front a real dev session. It counts every request, can inject failures (to exercise backoff and fallbacks), and enforces a hard request budget:

```bash
npm run dev:proxy                         # mock mode: deterministic embeddings and canned answers, zero cost
# then put GEMINI_BASE_URL=http://127.0.0.1:8765 in .env.local and run npm run dev
# GET http://127.0.0.1:8765/__stats shows requests and approximate tokens per call type

python -m devtools.ai_proxy --mode forward --budget 5   # relay to real Gemini, but stop after 5 requests
```

## Rate limits and safety

| Guard | Default | Notes |
|---|---|---|
| Indexing jobs | 5 per user per hour | Counted only after the request validates; max 2 pending per user |
| Questions | 30 per user per 10 min | |
| Sign-in / sign-up | 10 per IP per 10 min | |
| Gemini requests (all users) | 10 generations and 60 embedding batches per minute | Checked *before* calling the API |

Limits use a sliding window built from Postgres time buckets, serialised with advisory locks (`pg_advisory_xact_lock`), so they hold across threads and server instances. Everything is configurable (see `.env.example`).

Ingestion safety: https URLs on allow-listed hosts only (`github.com` by default); workspace names are validated, and clone paths are re-checked to stay inside the temp folder; clones run with hooks and symlinks disabled and a timeout; files must be small UTF-8 text of known types; `.env`, keys, tokens and files matching secret patterns are never read or embedded; repo text is treated as untrusted data in the prompt.

## API

All routes except health and auth need `Authorization: Bearer <token>`.

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/auth/signup`, `/api/auth/login` | Returns `{token, user}` |
| GET | `/api/me` | Current user |
| GET | `/api/repos` | Your library, with each repo's latest job |
| DELETE | `/api/repos/{name}` | Remove a repo and its vectors and graph |
| POST | `/api/ingest` | `{repository_url, repository_id}` queues a job (`202`) |
| GET | `/api/ingest/jobs/{id}` | Job stage, progress, error |
| POST | `/api/search/stream` | NDJSON events: `status`, `notice`, `sources`, `token`, `error`, `done` |
| POST | `/api/search` | Non-streaming `{answer, sources, notices}` |

## Deploy

**Backend on Render:** create a Blueprint from this repo (`render.yaml`) and fill in the secret env vars; `JWT_SECRET` is generated for you. Set `PRODUCTION_FRONTEND_URL` to your Vercel URL. The API runs the indexing worker in-process, and the Postgres queue means more instances are safe.

**Frontend on Vercel:** root directory `codeintelligence/apps/web`, with `NEXT_PUBLIC_API_URL` set to the Render URL. Redeploy after changing it.

Render's free tier sleeps when idle, so the first request can take 30-60 seconds.

## Project layout

```
codeintelligence/apps/ai-backend/
  main.py              routes, CORS, startup (tables + worker); entry point `uvicorn main:app`
  core/                config.py (env + limits), services.py (swappable singletons), dns_fallback.py
  security/            auth.py (bcrypt + JWT), validation.py (input checks), ratelimit.py (advisory locks + windows)
  pipeline/            jobs.py (queue + worker), ingestion.py (clone -> chunk -> embed -> index),
                       cloner.py, chunker.py, imports.py, overview.py
  storage/             models.py (tables), postgres_client.py, vector_client.py (Pinecone), graph_client.py (Neo4j)
  ai/                  gemini_client.py, embedding_client.py, search_engine.py (hybrid retrieval),
                       llm.py (fallback ladder), agent_engine.py (LangGraph flow)
  devtools/ai_proxy.py fake / metered Gemini     tests/   offline test suite
codeintelligence/apps/web/
  app/page.js        landing page    app/{login,signup}/   auth    app/app/page.js   workspace
  src/components/CodeConstellation.jsx   the Three.js scene
scripts/             cross-platform dev, setup and test helpers
```

## Limits to know about

- Public repositories only. At most 400 files, 200 KB per file and 400 chunks are indexed; the rest is reported as skipped.
- Login tokens live in `localStorage` (simple and works across Vercel and Render); an httpOnly cookie would be the hardening step for a public launch.
- The in-process worker shares the API's CPU; a separate worker service is the next scale step. Import extraction covers Python and JS/TS only.

## Troubleshooting

- **Port 8000 is in use** (Docker Desktop uses it): the backend runs on 8001.
- **"Failed to fetch":** the backend is down, or an old backend process still holds port 8001 (`netstat -ano | findstr :8001`). Press `Y` at "Terminate batch job" when stopping `npm run dev`.
- **Database host does not resolve:** the backend retries through Google and Cloudflare DNS automatically (`dns_fallback.py`).
- **Neo4j "Unable to retrieve routing information":** the backend uses the `certifi` CA bundle for Windows trust-store gaps; also check that your Aura instance is running (free instances pause when idle).
