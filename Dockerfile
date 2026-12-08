# Image du site, du serveur MCP et des tâches planifiées (docker-compose.yml et .prod.yml).
FROM python:3.12-slim-bookworm
COPY --from=ghcr.io/astral-sh/uv:0.13.4 /uv /bin/uv

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_NO_DEV=1
# Dépendances d'abord : cette couche reste en cache tant que uv.lock ne change pas.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-install-project
COPY src ./src
RUN uv sync --frozen

# Pas de compte root dans le conteneur.
RUN useradd --create-home --uid 1000 app
USER app
EXPOSE 8001
CMD ["uv", "run", "--no-sync", "energy", "mcp", "--http", "--host", "0.0.0.0", "--port", "8001"]
