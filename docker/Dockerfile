ARG PYTHON_VERSION=3.12
ARG UV_VERSION=0.13.13

# ==========================================
# Base stage: Python slim, common env, unprivileged user
# ==========================================
FROM python:${PYTHON_VERSION}-slim AS base

ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_PYTHON=/usr/local/bin/python \
    UV_PYTHON_DOWNLOADS=0 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_FROZEN=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH"

WORKDIR /app

RUN groupadd --system --gid 999 nonroot && \
    useradd --system --gid 999 --uid 999 --create-home nonroot

# ==========================================
# uv-bin stage: source of the uv binary (version pinned by global ARG)
# ==========================================
FROM ghcr.io/astral-sh/uv:${UV_VERSION} AS uv-bin

# ==========================================
# uv-base stage: adds uv (does not reach the final image)
# ==========================================
FROM base AS uv-base

COPY --from=uv-bin /uv /bin/uv

# ==========================================
# deps stage: installs only PyPI dependencies
# ==========================================
FROM uv-base AS deps

RUN --mount=type=cache,target=/root/.cache/uv,sharing=locked \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --no-install-project --no-dev

# ==========================================
# project stage: installs the non-editable package into site-packages
# README.md is required because pyproject.toml declares readme = "README.md"
# --reinstall-package: uv keys the cached wheel of a local project on pyproject.toml
# only, so editing src/ would otherwise reuse the stale cached build.
# ==========================================
FROM deps AS project

RUN --mount=type=cache,target=/root/.cache/uv,sharing=locked \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    --mount=type=bind,source=README.md,target=README.md \
    --mount=type=bind,source=src,target=src \
    uv sync --no-dev --no-editable --reinstall-package verificador-bot

# ==========================================
# final stage: only Python slim + venv, no uv or source code
# Config, roster and state (config/, docs/, data/) are mounted at runtime, not baked in.
# ==========================================
FROM base AS final

COPY --from=project /opt/venv /opt/venv

# Default webhook port. Only relevant when running in webhook mode (polling needs no port).
EXPOSE 8080

USER nonroot

ENTRYPOINT ["verificador-bot"]
