# syntax=docker/dockerfile:1
# Imagem da API de conciliação (ADR-0021). Build: docker compose build (ou docker build .).
# Não é publicada em registro nenhum.

ARG PYTHON_IMAGE=python:3.13-slim

# ---------------------------------------------------------------- uv (binário, tag fixa)
FROM ghcr.io/astral-sh/uv:0.13.10 AS uv

# ---------------------------------------------------------------- builder
FROM ${PYTHON_IMAGE} AS builder
COPY --from=uv /uv /uvx /bin/
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0 \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /src
# Só as dependências primeiro (camada em cache enquanto o uv.lock não muda); sem as de dev.
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-install-project
# Depois o projeto, instalado como pacote (não editável): o estágio final não precisa de src/.
COPY README.md ./
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable

# ---------------------------------------------------------------- runtime
FROM ${PYTHON_IMAGE} AS runtime
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app
WORKDIR /app
COPY --from=builder /app/.venv /app/.venv
# O Alembic roda nesta mesma imagem (serviço "migrate" do compose).
COPY alembic.ini ./
COPY migrations ./migrations
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
USER app
EXPOSE 8000
# Liveness: a imagem só garante o próprio processo; o banco é externo a ela (ADR-0021).
# O compose sobrepõe com /health/ready. Sem curl: a sonda usa o Python da imagem.
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/live', timeout=4)"]
# --no-access-log: o log de acesso do uvicorn registraria a query (inclusive a source) e cada
# health check; o log JSON da própria API (request_finished) continua.
CMD ["uvicorn", "conciliacao.api.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
