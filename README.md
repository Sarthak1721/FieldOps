# FieldOps AI

[![CI](https://github.com/Sarthak1721/FieldOps/actions/workflows/ci.yml/badge.svg)](https://github.com/Sarthak1721/FieldOps/actions/workflows/ci.yml)

An on-call assistant for software teams: what is broken, who is on it, and how
to fix it.

When a service breaks, its monitoring opens an incident, or a person does.
Somebody picks it up, and whoever fixes it writes down what worked. Next to that
live the team's guides, as Markdown or PDF: what to do when a service fails.
Anyone can ask a question in plain language and get an answer **grounded only in
those guides**, with the section or page it came from.

It comes with 108 real ones, the official runbooks of the
[prometheus-operator project](https://github.com/prometheus-operator/runbooks),
so there is something to ask from the first minute.

![The home page: Checkout API is down, three unresolved incidents, and who is on them](docs/home.png)

> **The design decision worth knowing about:** if nothing retrieved clears a
> similarity floor, the language model is never called at all. The system
> returns a refusal, not a guess.
>
> A model handed a question with no context will answer it anyway — fluently
> and confidently. In the middle of an outage, a confident wrong command is
> worse than no answer, so "I don't have that in the guides" is a feature
> rather than a failure.
>
> The same rule applies on the way out: an answer that cites nothing is
> withheld, not shown with a warning.

### How a question finds its guide

```
"My app starts, dies and starts again"
    │
    ├──▶  by meaning    pgvector: which pieces say something similar?
    ├──▶  by words      Postgres full-text search: which share its words?
    ▼
both rankings merged  ──▶  nothing close enough? "Not in the guides." No AI call.
    │
    ▼
the best five guides, whole  ──▶  the AI  ──▶  an answer that says where, [1] [2]
```

- **Markdown is cut at its headings.** One section is one searchable piece, and
  a block of commands stays together. A PDF has no headings to go by, so it is
  cut by length.
- **Every piece is searched together with the name of its guide, spelled out.**
  The guide is called `KubePodCrashLooping`, and people ask about a pod that keeps
  crashing. "Restart the pod" on its own could be from anywhere.
- **Two searches, because neither finds everything.** Meaning knows that a guide
  about clocks answers a question about NTP, although it never says "NTP". Words
  find an alert whose exact name was typed, all 108 of them. Positions in the two
  lists are added up, because the scores cannot be compared (Reciprocal Rank
  Fusion).
- **Found by the piece, answered from the whole guide.** The question matches
  the section that describes the problem. The fix is in the one below it.

### How often it finds the right guide

Measured, not assumed. `python -m evaluation.run` asks 85 questions in everyday
words that the 108 runbooks answer, and counts how often a right one comes up:

| Search | First | In the top 3 | In the top 5 |
|---|---:|---:|---:|
| The first version: cut every 1,000 characters, by meaning | 40% | 66% | 73% |
| Now, only by meaning | 55% | 74% | 81% |
| Now, only by words | 45% | 64% | 69% |
| **Now, both together** | **55%** | **74%** | **84%** |

An answer is built from the best five, so the last column is the one that counts.

It also asks 30 questions that no guide answers, from Redis to butter chicken. 17
are refused without asking the AI, because nothing comes close enough. The other
13 look enough like something in the guides that only reading them can tell, and
that is left to the AI. How well it does that is not measured yet.

CI repeats this on every pull request, puts the numbers on the summary page of
the run, and fails if the last column falls below 80%.

### What happens to an incident

```
open  ──▶  acknowledged  ──▶  resolved
```

- **A critical incident marks its service as down**, and resolving the last one
  marks it healthy again. Nobody has to remember to do either.
- **Only one person can acknowledge it.** When two press the button in the same
  second, one gets it and the other is told who has it.
- **Nobody can resolve it without saying what fixed it.** That is the part the
  next person needs.
- **It links to the guides with the problem already filled in**, for the right
  service.

### How an alert becomes an incident

```
Prometheus  ──▶  Alertmanager  ──▶  POST /api/v1/alerts  ──▶  an incident, and its guide
```

![An incident that an alert opened: what is affected, and a button for the guide with the same name](docs/alert.png)

- **One problem is one incident.** Three pods that crash for the same reason are
  three alerts in one incident. Alertmanager repeats itself, sends a message
  again if it gets no answer, and in a cluster would rather say something twice
  than not at all. None of that opens a second one.
- **The guide is there without a search and without an AI.** Runbooks are named
  after the alert they are for, so the one with the same name is the right one.
- **If the alert stops before anybody has looked, the incident closes by itself.**
  If somebody has picked it up, it stays theirs. They are the one who knows why
  it stopped, and the next person needs that sentence.
- **Every service has a key of its own.** The key says which service a message is
  about, a lead can replace it, and the database only has a hash of it.

You do not need a monitoring system to see it. Once FieldOps is running (see
below), this lets a pod in the demo cluster crash, and recover:

```bash
docker compose exec api python send_alert.py          # without Docker: in backend/
docker compose exec api python send_alert.py --stop
```

For a real one, create a key on the page of a service. It comes with the
`receivers` part of this `alertmanager.yml`, and the route is up to you:

```yaml
route:
  receiver: your-default
  routes:
    - receiver: fieldops-checkout-api
      matchers: [service="checkout-api"]
      group_by: [alertname]       # one incident for each
      continue: true
    - receiver: your-default      # without this, it would not hear of them any more

receivers:
  - name: your-default
  - name: fieldops-checkout-api
    webhook_configs:
      - url: http://localhost:8000/api/v1/alerts
        http_config:
          authorization:
            credentials: fieldops_...
```

That was tried with Prometheus 2.45 and Alertmanager 0.26. Grafana documents the
same format for its webhooks, which has not been tried. Anything else can send
the few fields that `backend/send_alert.py` does.

---

## Run it

One command brings up Postgres, the API, the worker that indexes guides and
the frontend, health-gated in order:

```bash
cp backend/.env.example backend/.env      # then set JWT_SECRET_KEY
docker compose up -d --build
docker compose exec api python seed.py    # first run only: demo users, incidents, guides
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
| Lead | `lead@fieldops.dev` | `lead1234` | also add and change services, upload guides, and connect monitoring |
| Admin | `admin@fieldops.dev` | `admin123` | also create accounts, through the API |

These are demo accounts for a local database. `seed.py` refuses to run unless
`ENVIRONMENT=local`.

Written answers need an LLM key — set `LLM_PROVIDER` to `gemini` or
`anthropic` in `backend/.env` and supply the matching key. **Without one, or
when the provider is down, the Ask page shows the parts of the guides that fit
the question instead.** The search runs entirely on your own machine, and a
missing optional integration is a degraded feature, never a dead process.

Every question is a paid LLM call, so each person may ask 10 a minute and 200
a day. `ASK_LIMIT_PER_MINUTE` and `ASK_LIMIT_PER_DAY` change that.

---

## Stack

| Layer | Choice |
|---|---|
| API | FastAPI 0.115, Pydantic v2, async SQLAlchemy 2.0 + asyncpg |
| Database | PostgreSQL 16, Alembic migrations |
| Search by meaning | pgvector with an HNSW index, cosine distance |
| Search by words | PostgreSQL full-text search, a generated `tsvector` with a GIN index |
| Embeddings | fastembed / ONNX, `BAAI/bge-small-en-v1.5`, 384 dimensions |
| Answers | Anthropic or Google Gemini, behind a `Protocol` so either is swappable |
| Background work | One worker process, with a PostgreSQL table as its queue |
| Alerts | The webhook format of Prometheus Alertmanager, one hashed key per service |
| Auth | JWT access + refresh with rotation, bcrypt, three roles |
| Frontend | React 18, TypeScript strict, Vite, Tailwind v4, React Router 7, TanStack Query |
| Tests | pytest (552) and Vitest (165) |
| CI | GitHub Actions — lint, typecheck, tests, search accuracy, build, migration drift, secret scan |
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
| `backend/app/services/alert.py` | Why a message is not an event, and what an alert may and may not close |
| `backend/app/services/guide.py` | Both searches together, and why an answer is built from whole guides |
| `backend/app/repositories/guide.py` | The two queries, and how a vector index can come back nearly empty although the table is full |
| `backend/app/services/chunking.py` | Cutting Markdown without cutting a command, and what real guides do to code that expects tidy ones |
| `backend/evaluation/run.py` | How the search is measured, and against what |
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
python seed.py              # first run only: demo users, incidents and guides
uvicorn app.main:app --reload
```

```bash
# in a second terminal, with the same virtual environment active
cd backend
python -m app.worker        # indexes uploaded guides
```

Without the worker, guides are accepted but stay "Queued".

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
python -m evaluation.run    # does the search still find the right guide?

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

- **Nobody is paged.** An alert opens an incident, and this shows it to whoever
  is looking. It does not call or message anybody.
- **An alert that comes and goes opens an incident every time it comes**, unless
  somebody has picked up the one before. How long it has to last is set where it
  comes from, with `for:` in the Prometheus rule.
- **One guide is indexed at a time.** Uploads wait their turn and survive a
  restart. One that was half done when the worker died is marked `failed`
  rather than re-queued: retrying work that died *because of the file* would
  crash the parser on every boot forever. Uploading the same file again
  retries it.
- **Uploaded files live on a Docker volume**, not object storage. Fine for one
  node; replicas cannot share a filesystem.
- **Rate limiting is in-process**, for sign-ins and for questions alike. It is
  correct for one API process, approximate for several, and starts again from
  zero on a restart. Redis is the fix.
- **The embedding model downloads on first use**, once in the API and once in
  the worker, so a fresh container needs network at startup. Baking it into
  the image is an image-size trade-off not yet made.
- **The questions behind the accuracy numbers were written for that purpose**,
  before looking at any result, but not collected from people on call. The
  settings of the search were chosen with the same ones. So they compare one
  search with another, and do not promise a success rate.
- **The guides have to be in English.** Both the embedding model and the
  full-text search are set up for it.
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

The runbooks in `backend/sample_guides` belong to the prometheus-operator
project and are under the Apache License 2.0. The
[README](backend/sample_guides/README.md) in there says exactly which ones.
