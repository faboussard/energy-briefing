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
    # Délai maximal d'une requête SQL (côté QuestDB, envoyé à chaque connexion) : une requête
    # lourde du modèle ne peut pas monopoliser la base. Les requêtes du site durent < 1 s.
    qdb_statement_timeout_ms: int = field(
        default_factory=lambda: int(_env("QDB_STATEMENT_TIMEOUT_MS", "10000"))
    )
    qdb_connect_timeout_s: int = field(
        default_factory=lambda: int(_env("QDB_CONNECT_TIMEOUT_S", "5"))
    )

    # Sources
    entsoe_token: str = field(default_factory=lambda: _env("ENTSOE_TOKEN"))
    agsi_key: str = field(default_factory=lambda: _env("AGSI_API_KEY"))
    power_zones: tuple[str, ...] = field(
        default_factory=lambda: tuple(_env("POWER_ZONES", "FR,DE").split(","))
    )
    # Flux RSS ignorés, par nom (sources/news.FEEDS), séparés par des virgules : ceux qui
    # refusent l'adresse du VPS (403), pour ne pas marquer l'ingestion en échec partiel chaque jour.
    news_skip_feeds: tuple[str, ...] = field(
        default_factory=lambda: tuple(
            name.strip() for name in _env("NEWS_SKIP_FEEDS").split(",") if name.strip()
        )
    )
    storage_countries: tuple[str, ...] = field(
        default_factory=lambda: tuple(_env("STORAGE_COUNTRIES", "FR,DE,EU").split(","))
    )

    # Le TTF de Yahoo Finance n'est pas redistribuable : il n'est téléchargé et publié (site,
    # point du jour, assistant) que si PUBLISH_TTF=true, en local seulement.
    publish_ttf: bool = field(default_factory=lambda: _env("PUBLISH_TTF", "false") == "true")
    # Cours des ETF : même source (Yahoo), mêmes conditions. Téléchargés et publiés (page ETF,
    # point du jour, assistant) seulement si PUBLISH_ETF=true : coupés en une ligne au besoin.
    publish_etf: bool = field(default_factory=lambda: _env("PUBLISH_ETF", "false") == "true")
    # CoinGecko : sans clé, l'API publique suffit (un an d'historique). Clé « Demo » gratuite
    # facultative (moins de refus pour limite de débit). Mention « Data provided by CoinGecko »
    # avec lien obligatoire sur le site.
    coingecko_api_key: str = field(default_factory=lambda: _env("COINGECKO_API_KEY"))

    # Modèle de langage : n'importe quelle API compatible OpenAI.
    # En local : Ollama (http://127.0.0.1:11434/v1). En ligne : OVHcloud AI Endpoints
    # (https://oai.endpoints.kepler.ai.cloud.ovh.net/v1), Mistral, etc.
    llm_base_url: str = field(
        default_factory=lambda: _env("LLM_BASE_URL", "http://127.0.0.1:11434/v1").rstrip("/")
    )
    llm_api_key: str = field(default_factory=lambda: _env("LLM_API_KEY"))
    llm_model: str = field(default_factory=lambda: _env("LLM_MODEL", "qwen3:8b"))
    # reasoning_effort envoyé au modèle (vide = paramètre non envoyé). Les modèles qui
    # « réfléchissent » (Qwen3...) répondent bien plus vite avec "none" : utile pour le chat.
    llm_reasoning_chat: str = field(default_factory=lambda: _env("LLM_REASONING_CHAT", "none"))
    llm_reasoning_brief: str = field(default_factory=lambda: _env("LLM_REASONING_BRIEF"))
    # Second appel au modèle pour corriger le français du point du jour (chiffres protégés).
    brief_proofread: bool = field(default_factory=lambda: _env("BRIEF_PROOFREAD", "true") == "true")

    # Assistant public (phase 6). Limites par adresse IP et pour tout le site, en mémoire :
    # elles repartent de zéro au redémarrage du site, ce qui suffit pour un seul serveur.
    chat_enabled: bool = field(default_factory=lambda: _env("CHAT_ENABLED", "true") == "true")
    # Outils SQL libres (list_tables, describe_table, run_query) : en local seulement.
    chat_sql_tools: bool = field(default_factory=lambda: _env("CHAT_SQL_TOOLS", "true") == "true")
    chat_per_ip_per_hour: int = field(
        default_factory=lambda: int(_env("CHAT_PER_IP_PER_HOUR", "10"))
    )
    chat_daily_quota: int = field(default_factory=lambda: int(_env("CHAT_DAILY_QUOTA", "200")))
    chat_max_concurrent: int = field(default_factory=lambda: int(_env("CHAT_MAX_CONCURRENT", "2")))
    chat_timeout_s: int = field(default_factory=lambda: int(_env("CHAT_TIMEOUT_S", "120")))
    # Durée de vie (s) des réponses mises en cache pour les premières questions ; 0 : pas de cache.
    chat_cache_ttl_s: int = field(default_factory=lambda: int(_env("CHAT_CACHE_TTL_S", "3600")))

    # Routes de données du site : résultat gardé N secondes en mémoire (0 : pas de cache).
    # Un robot qui les appelle en boucle ne relance pas une requête SQL à chaque fois.
    api_cache_ttl_s: int = field(default_factory=lambda: int(_env("API_CACHE_TTL_S", "60")))
    # Pages /docs, /redoc, /openapi.json de FastAPI : utiles en local, coupées en production.
    api_docs: bool = field(default_factory=lambda: _env("API_DOCS", "true") == "true")

    # Référencement : adresse publique (liens canoniques, plan du site), autrice citée dans les
    # pages et les données structurées, liens vers ses profils (LinkedIn, GitHub), séparés par
    # des virgules. Code de vérification Google Search Console : facultatif (balise meta).
    site_url: str = field(
        default_factory=lambda: _env("SITE_URL", "https://market-brief.duckdns.org").rstrip("/")
    )
    author_name: str = field(default_factory=lambda: _env("AUTHOR_NAME", "Fanny Boussard"))
    author_links: tuple[str, ...] = field(
        default_factory=lambda: tuple(
            url.strip()
            for url in _env(
                "AUTHOR_LINKS",
                "https://www.linkedin.com/in/fanny-boussard-5895b788/,https://github.com/faboussard",
            ).split(",")
            if url.strip().startswith("https://")
        )
    )
    google_site_verification: str = field(default_factory=lambda: _env("GOOGLE_SITE_VERIFICATION"))


settings = Settings()
