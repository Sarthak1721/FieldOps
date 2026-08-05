# FieldOps AI

Industrial asset inspection & maintenance assistant.

Field technicians log inspections against industrial assets (pumps, compressors,
valves). Equipment manuals are uploaded as PDFs and indexed into a vector store.
An LLM then answers operational questions — *"why is bearing temperature high on
PUMP-014?"* — grounded in both the manual text and that asset's inspection history.

## Stack

| Layer     | Choice                                      |
|-----------|---------------------------------------------|
| API       | FastAPI + Pydantic v2                       |
| Database  | PostgreSQL + SQLAlchemy 2.x + Alembic       |
| Vectors   | pgvector (inside the same Postgres)         |
| AI        | LangChain (retrieval + prompt orchestration)|
| Auth      | JWT access/refresh tokens, bcrypt hashing   |
| Frontend  | React + Vite + Tailwind CSS                 |
| Testing   | pytest                                      |
| CI/CD     | GitHub Actions                              |
| Packaging | Docker + docker-compose                     |

## Architecture

Strict one-way dependency flow. A layer may only call the layer below it.

```
HTTP request
    │
    ▼
Router      app/api/v1/routes/   HTTP concerns only: URL, status, schemas
    │
    ▼
Service     app/services/        business rules, orchestration, transactions
    │
    ▼
Repository  app/repositories/    the only place SQL / ORM queries live
    │
    ▼
Database    PostgreSQL
```

Cross-cutting, usable from anywhere: `app/core/` (config, logging, security),
`app/schemas/` (API contracts), `app/models/` (ORM tables).

## Local setup (Windows / PowerShell)

```powershell
cd D:\Projects\fieldops-ai\backend

python -m venv .venv
.\.venv\Scripts\Activate.ps1

pip install --upgrade pip
pip install -r requirements-dev.txt

Copy-Item .env.example .env
```

Run the server:

```powershell
uvicorn app.main:app --reload
```

* API:  http://127.0.0.1:8000/api/v1/health
* Docs: http://127.0.0.1:8000/docs

Start the database and apply migrations:

```powershell
cd D:\Projects\fieldops-ai
docker compose up -d          # Postgres 16 + pgvector on host port 5433

cd backend
alembic upgrade head          # bring the schema to the latest revision
alembic current               # which revision the database is on
alembic check                 # does the schema match the models?
```

The schema changes **only** via a migration. Never call
`Base.metadata.create_all()` — it creates missing tables but never alters
existing ones, so it silently does nothing the moment a table already exists.

Run the checks:

```powershell
pytest              # everything (the slow tests open real sockets)
pytest -m "not slow"  # sub-second feedback loop
ruff check .        # lint
ruff format .       # format
```

## Project status

- [x] Phase 1 — scaffolding, config, logging, health endpoint, first tests
- [x] Phase 2 — PostgreSQL, SQLAlchemy, Alembic migrations, Asset model
- [x] Phase 3 — assets CRUD, error handling, sorting, status transitions, soft delete
- [x] Phase 4A — users, bcrypt, JWT access + refresh tokens
- [x] Phase 4B — role enforcement, logout/revocation, login rate limiting
- [x] Phase 5 — inspections, relationships, eager loading, the N+1 problem
- [x] Phase 6A — PDF upload, chunking, embeddings, pgvector, semantic search
- [x] Phase 6B — grounded LLM answers with citations (Anthropic)
- [ ] Phase 7 — React + Vite + Tailwind frontend
- [ ] Phase 8 — Docker, GitHub Actions, deployment
