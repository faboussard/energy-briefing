# Image du site, du serveur MCP et des tâches planifiées (docker-compose.yml et .prod.yml).
# Construite et publiée par la CI (.github/workflows/ci.yml) sur ghcr.io ; le VPS ne fait que
# la télécharger. Deux étapes : uv et son cache restent dans l'étape de construction, l'image
# finale ne contient que Python, l'environnement virtuel et le code.

# --- Étape 1 : installation des dépendances avec uv -----------------------------------------
FROM python:3.12-slim-bookworm AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.4 /uv /bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_NO_DEV=1 UV_PYTHON_DOWNLOADS=never
# Dépendances d'abord : cette couche reste en cache tant que uv.lock ne change pas. Le cache de
# uv est monté le temps de la commande, il n'entre pas dans l'image (230 Mo de gagnés).
COPY pyproject.toml uv.lock README.md ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-install-project
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-editable

# --- Étape 2 : image d'exécution, sans uv -----------------------------------------------------
FROM python:3.12-slim-bookworm
WORKDIR /app
# Pas de compte root dans le conteneur.
RUN useradd --create-home --uid 1000 app
COPY --from=build /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1
USER app
EXPOSE 8001
CMD ["energy", "mcp", "--http", "--host", "0.0.0.0", "--port", "8001"]
