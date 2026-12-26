# FieldOps AI

[![CI](https://github.com/Sarthak1721/FieldOps/actions/workflows/ci.yml/badge.svg)](https://github.com/Sarthak1721/FieldOps/actions/workflows/ci.yml)

An on-call assistant for software teams: what is broken, who is on it, and how
to fix it.

When a service breaks, somebody opens an incident, somebody picks it up, and
whoever fixes it writes down what worked. Next to that live the team's guides:
PDFs that say what to do when a service fails. They are chunked, embedded and
indexed into pgvector, so anyone can ask a question in plain language and get
an answer **grounded only in those guides**, with the page it came from.

![The home page: Checkout API is down, two unresolved incidents, and who is on them](docs/home.png)

> **The design decision worth knowing about:** if nothing retrieved clears a
> similarity floor, the language model is never called at all. The system
> returns a refusal, not a guess.
>
> A model handed a question with no context will answer it anyway — fluently
> and confidently. In the middle of an outage, a confident wrong command is
> worse than no answer, so "I don't have that in the guides" is a feature
> rather than a failure.
>
> The same rule applies on the way out: an answer that cites no page is
> withheld, not shown with a warning.

### What happens to an incident

```
open  ──▶  acknowledged  ──▶  resolved
```

- **A critical incident marks its service as down**, and resolving the last one
  marks it healthy again. Nobody has to remember to do either.
- **Only one person can acknowledge it.** When two press the button in the same
  second, one gets it and the other is told who has it.
- **It cannot be resolved without saying what fixed it.** That is the part the
  next person needs.
- **It links to the guides with the question already filled in**, for the right
  service.

---

## Run it

One command brings up Postgres, the API, the worker that indexes guides and
the frontend, health-gated in order:

```bash
cp backend/.env.example backend/.env      # then set JWT_SECRET_KEY
docker compose up -d --build
docker compose exec api python seed.py    # first run only: demo users and incidents
```

| | |
|---|---|
| Web | http://localhost:8080 |
| API | http://localhost:8000/api/v1/health |
| API docs | http://localhost:8000/docs |

A new database has no users, and only an admin can create one, so the seed step
is what lets you sign in:

| Role | Email | Password | May |
|---|---|---|---|
| Engineer | `engineer@fieldops.dev` | `engineer123` | open, pick up and resolve incidents, and ask questions |
| Lead | `lead@fieldops.dev` | `lead1234` | also add and change services, and upload guides |
| Admin | `admin@fieldops.dev` | `admin123` | also create accounts, through the API |

These are demo accounts for a local database. `seed.py` refuses to run unless
`ENVIRONMENT=local`.

The answering feature needs an LLM key — set `LLM_PROVIDER` to `gemini` or
`anthropic` in `backend/.env` and supply the matching key. **Without one the
app runs normally and `/ask` returns 503:** a missing optional integration is
a degraded feature, never a dead process.

Every question is a paid LLM call, so each person may ask 10 a minute and 200
a day. `ASK_LIMIT_PER_MINUTE` and `ASK_LIMIT_PER_DAY` change that.

---

## Stack

| Layer | Choice |
|---|---|
| API | FastAPI 0.115, Pydantic v2, async SQLAlchemy 2.0 + asyncpg |
| Database | PostgreSQL 16, Alembic migrations |
| Vectors | pgvector with an HNSW index, cosine distance |
| Embeddings | fastembed / ONNX, `BAAI/bge-small-en-v1.5`, 384 dimensions |
| Answers | Anthropic or Google Gemini, behind a `Protocol` so either is swappable |
| Background work | One worker process, with a PostgreSQL table as its queue |
| Auth | JWT access + refresh with rotation, bcrypt, three roles |
| Frontend | React 18, TypeScript strict, Vite, Tailwind v4, React Router 7, TanStack Query |
| Tests | pytest (367) and Vitest (117) |
| CI | GitHub Actions — lint, typecheck, tests, build, migration drift, secret scan |
| Packaging | Multi-stage Docker, nginx, docker compose |

Embeddings run locally on CPU. No embedding data leaves the machine; only the
final question and its retrieved excerpts reach the LLM provider.

---

## Architecture

Strict one-way dependency flow — a layer may only call the layer below it.

```
HTTP request
    │
    ▼
Router      app/api/v1/routes/   HTTP only: URLs, status codes, schemas
    │                            no branching, no queries
    ▼
Service     app/services/        business rules, orchestration, transactions
    │
    ▼
Repository  app/repositories/    the only place SQL and ORM queries live
    │
    ▼
PostgreSQL
```

The test for whether it is working: **swap the database and count the files
that change.** One layer.

Cross-cutting: `app/core/` (config, logging, security, rate limiting),
`app/schemas/` (API contracts), `app/models/` (ORM tables).

Separate schemas per direction — `ServiceCreate`, `ServiceUpdate`,
`ServiceRead` — because the fields differ by direction and one shared class
would force every field to be optional, destroying validation on create and
opening the door to mass assignment. `ServiceRead` is a security boundary: a
new column stays private until someone deliberately exposes it.

"Service" means two things here, and there is no way around it: the things a
team runs, and the layer that holds the business rules. The rules for the
former live in `ServiceCatalog`, so that nothing is called `ServiceService`.

---

## What is worth reading

If you are looking through this as a portfolio piece, these are the files where
the reasoning lives:

| File | Why |
|---|---|
| `backend/app/services/rag.py` | The refusal path, and the system/user prompt split as a security boundary |
| `backend/app/services/incident.py` | One transaction for an incident and its service, and the race that leaves a service "down" with nothing wrong |
| `backend/tests/test_incidents_api.py` | That race and three others, reproduced on two real connections |
| `backend/app/repositories/guide.py` | The vector query — why the operator must match the index, why the similarity floor is applied after the limit |
| `backend/app/worker.py` | A durable queue without Redis or Celery, and how a dead worker is noticed |
| `backend/app/core/security.py` | bcrypt's 72-byte limit, JWT type claims as an authorization boundary |
| `frontend/src/lib/apiClient.ts` | Single-flight token refresh, and the stampede it prevents |
| `frontend/src/lib/redirect.ts` | Open-redirect handling, including the protocol-relative and control-character bypasses |
| `.github/workflows/ci.yml` | Which checks exist, and why each one is there |

Comments throughout explain **why**, not what. Several record a bug that
motivated the line.

---

## Development

```bash
cd backend
python -m venv .venv && source .venv/bin/activate   # Windows: .\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
cp .env.example .env

docker compose up -d db     # Postgres 16 + pgvector on host port 5433
alembic upgrade head
python seed.py              # first run only: demo users and incidents
uvicorn app.main:app --reload
```

```bash
# in a second terminal, with the same virtual environment active
cd backend
python -m app.worker        # indexes uploaded guides
```

Without the worker, uploads are accepted but stay "Queued".

```bash
cd frontend
npm ci
npm run dev                 # http://localhost:5173
```

The dev server deliberately has **no proxy** to the API, so the browser talks
cross-origin exactly as it does in production. That is what surfaced a missing
CORS configuration immediately rather than on a deploy.

### Checks

```bash
# backend
pytest                      # everything, including integration
pytest -m "not integration and not slow"    # sub-second feedback loop
ruff check .
alembic check               # have the models drifted from the migrations?

# frontend
npm run verify              # typecheck (×2) → lint → test → build
```

`npm run typecheck` runs twice on purpose: once over `src/` **without** the
test runner's globals, once over `tests/` with them. Listing them in one
config made `describe` and `expect` ambient inside application code —
compiles, ships, throws in a browser.

Schema changes go through a migration, always. Never
`Base.metadata.create_all()`: it creates missing tables and never alters
existing ones, so it silently does nothing the moment a table exists.

---

## Known limitations

Deliberate, with the reasoning recorded where each shortcut lives. Listed
because a system whose compromises are undocumented is harder to trust than
one whose compromises are stated.

- **Alerts do not open incidents yet.** A person does, and nobody is paged:
  this shows what is wrong to whoever is looking.
- **One guide is indexed at a time.** Uploads wait their turn and survive a
  restart. One that was half done when the worker died is marked `failed`
  rather than re-queued: retrying work that died *because of the file* would
  crash the parser on every boot forever. Uploading the same file again
  retries it.
- **Uploaded PDFs live on a Docker volume**, not object storage. Fine for one
  node; replicas cannot share a filesystem.
- **Rate limiting is in-process**, for sign-ins and for questions alike. It is
  correct for one API process, approximate for several, and starts again from
  zero on a restart. Redis is the fix.
- **The embedding model downloads on first use**, once in the API and once in
  the worker, so a fresh container needs network at startup. Baking it into
  the image is an image-size trade-off not yet made.
- **There is no endpoint to delete a guide.**
- **Route guards are not security.** They control what renders;
  `require_role` on the backend is the enforcement.

---

## Where it came from

FieldOps began as a tool for industrial equipment, with assets, inspections and
manuals. The idea worth keeping was the answers: grounded, cited, and refused
when there is nothing to ground them in. The last equipment version is tagged
[`equipment-version`](https://github.com/Sarthak1721/FieldOps/tree/equipment-version).

---

## Licence

MIT. See [LICENSE](LICENSE).
