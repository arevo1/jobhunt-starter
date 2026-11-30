# jobhunt in a container: `make build`, then `make run` / `make dry-run` (see README "Docker").
# config/ and data/ are volumes; .env and ~/.aws are mounted at run time, never copied in (.dockerignore).
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.8.22 /uv /usr/local/bin/uv

# TZ: "today" (budget day, draft cap, digest) is the container's local day, so it must match the 07:30 IST
# schedule. Override with -e TZ=... if you live elsewhere.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_SYSTEM_PYTHON=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    TZ=Asia/Kolkata

RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Dependencies (incl. the self-contained `typst` wheel) first, so a code change doesn't reinstall them.
COPY pyproject.toml ./
RUN --mount=type=cache,target=/root/.cache/uv uv pip install -r pyproject.toml

# Fonts are bundled, so Typst renders the resume with no network. The package is installed editable from
# /app so its repo root (fonts, run manifests) is /app.
COPY assets/fonts assets/fonts
COPY src src
RUN uv pip install --no-deps -e .

RUN useradd --create-home --uid 1000 app && mkdir -p /app/config /app/data && chown app:app /app/data
USER app
ENV HOME=/home/app \
    JOBHUNT_CONFIG_DIR=/app/config \
    JOBHUNT_DATA_DIR=/app/data
VOLUME ["/app/config", "/app/data"]

ENTRYPOINT ["jobhunt"]
CMD ["run"]
