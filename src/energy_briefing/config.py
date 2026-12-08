"""Réglages, lus dans les variables d'environnement (et dans un fichier .env s'il existe)."""

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load_dotenv(path: Path) -> None:
    """Charge KEY=VALUE depuis .env sans écraser les variables déjà définies."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv(ROOT / ".env")


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


@dataclass(frozen=True)
class Settings:
    # QuestDB
    qdb_host: str = field(default_factory=lambda: _env("QDB_HOST", "127.0.0.1"))
    qdb_http_port: int = field(default_factory=lambda: int(_env("QDB_HTTP_PORT", "9000")))
    qdb_pg_port: int = field(default_factory=lambda: int(_env("QDB_PG_PORT", "8812")))
    qdb_admin_user: str = field(default_factory=lambda: _env("QDB_ADMIN_USER", "admin"))
    qdb_admin_password: str = field(default_factory=lambda: _env("QDB_ADMIN_PASSWORD", "quest"))
    qdb_readonly_user: str = field(default_factory=lambda: _env("QDB_READONLY_USER", "reader"))
    qdb_readonly_password: str = field(
        default_factory=lambda: _env("QDB_READONLY_PASSWORD", "reader")
    )

    # Sources
    entsoe_token: str = field(default_factory=lambda: _env("ENTSOE_TOKEN"))
    agsi_key: str = field(default_factory=lambda: _env("AGSI_API_KEY"))
    power_zones: tuple[str, ...] = field(
        default_factory=lambda: tuple(_env("POWER_ZONES", "FR,DE").split(","))
    )
    storage_countries: tuple[str, ...] = field(
        default_factory=lambda: tuple(_env("STORAGE_COUNTRIES", "FR,DE,EU").split(","))
    )

    # Modèle de langage
    llm_provider: str = field(default_factory=lambda: _env("LLM_PROVIDER", "ollama"))
    ollama_url: str = field(default_factory=lambda: _env("OLLAMA_URL", "http://127.0.0.1:11434"))
    ollama_model: str = field(default_factory=lambda: _env("OLLAMA_MODEL", "mistral-small3.2"))
    anthropic_model: str = field(
        default_factory=lambda: _env("ANTHROPIC_MODEL", "claude-sonnet-5-5")
    )

    # Page web
    chat_url: str = field(default_factory=lambda: _env("CHAT_URL", "http://127.0.0.1:3000"))


settings = Settings()
