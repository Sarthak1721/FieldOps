# ---------------------------------------------------------------------------
# Backend image — multi-stage.
#
# WHY TWO STAGES AND NOT ONE
#
# Compiling asyncpg and the ONNX runtime that fastembed needs pulls in gcc,
# g++ and a pile of headers. Those are needed to BUILD and never to RUN. A
# single-stage image ships all of them, which costs several hundred megabytes
# and — the part that matters more — hands anyone who gets code execution a
# working compiler inside the container.
#
# The builder stage compiles into a virtualenv; the runtime stage copies the
# finished venv and nothing else. Same behaviour, a fraction of the surface.
# ---------------------------------------------------------------------------

FROM python:3.10-slim-bookworm AS builder

# Pinned to 3.10 because pyproject.toml says target-version = "py310" and ruff
# uses that to decide which syntax is safe to suggest. Claiming one version
# while running another means it can propose code that crashes at runtime.

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential \
    # Deleting the apt lists IN THE SAME LAYER is the point. A separate RM
    # layer leaves the files in the layer beneath, still in the image, still
    # downloadable. Docker layers are append-only: deleting a file makes it
    # invisible, not absent.
    && rm -rf /var/lib/apt/lists/*

# A virtualenv even inside a container. It gives one directory to copy into
# the runtime stage, rather than trying to work out which parts of
# /usr/local/lib/python3.10 are ours.
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# DEPENDENCIES BEFORE SOURCE, and the ordering is the whole reason builds are
# fast. Docker caches each layer against the files it copied: requirements.txt
# changes rarely, application code changes constantly. Reverse these two and
# every edit to a route handler reinstalls SQLAlchemy, asyncpg and the ONNX
# runtime from scratch.
COPY requirements.txt ./
RUN pip install -r requirements.txt


FROM python:3.10-slim-bookworm AS runtime

# A NON-ROOT USER, created before anything is copied.
#
# Containers are not a security boundary on their own. A process running as
# root inside one is root against the container filesystem, and any kernel
# escape starts from uid 0 rather than from an unprivileged account. This is
# two lines and removes an entire escalation step.
RUN useradd --create-home --uid 10001 fieldops

ENV PATH="/opt/venv/bin:$PATH" \
    # Never write .pyc files: they are useless in an immutable image and only
    # make the layer bigger.
    PYTHONDONTWRITEBYTECODE=1 \
    # Unbuffered stdout, or logs sit in a pipe buffer and arrive late — or not
    # at all if the process is killed. Every container log aggregator reads
    # stdout, so buffering there is losing the evidence of a crash.
    PYTHONUNBUFFERED=1

COPY --from=builder /opt/venv /opt/venv

WORKDIR /app
# --chown at copy time rather than a later RUN chown. A separate chown
# rewrites every file into a new layer, roughly doubling the image size for
# no change in content.
COPY --chown=fieldops:fieldops . .

# Where uploaded manuals land. Created and chowned here so the directory
# exists and is writable before the process drops to a non-root user.
#
# Deliberately NO `VOLUME` instruction. It looks like documentation and
# behaves like a trap: any `docker run` without an explicit `-v` then creates
# an ANONYMOUS volume, which accumulates invisibly and holds data nobody can
# find. Compose declares the named volume instead, where it is readable.
RUN mkdir -p /app/storage/manuals && chown -R fieldops:fieldops /app/storage

USER fieldops

EXPOSE 8000

# The readiness probe built in Phase 1, finally used for what it is for.
# Liveness would be /health — "the process is up". This is /health/ready —
# "the process can serve traffic", which additionally checks the database.
# Compose waits on this before starting anything that depends on the API.
HEALTHCHECK --interval=10s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health/ready', timeout=4).status == 200 else 1)"

# NO --reload, and no shell form.
#
# Exec form (a JSON array) makes uvicorn PID 1, so it receives SIGTERM
# directly and can drain connections. Shell form wraps it in /bin/sh, which
# does NOT forward signals — the container then ignores `docker stop` until
# the 10-second timeout and gets SIGKILLed mid-request, every single deploy.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
