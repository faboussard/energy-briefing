"""Outillage des tests d'intégration : un QuestDB jetable, lancé et détruit par les tests.

- Un conteneur par session de tests (5 à 10 s de démarrage), sur des ports libres choisis
  par Docker : il ne touche ni à la base de dev (ports 9000 et 8812) ni à ses données.
- Toutes les tables sont supprimées puis recréées avant chaque test : chaque test part
  d'une base vide.
- L'image doit déjà être présente (même version que docker-compose.yml) : les tests ne
  téléchargent rien. Sans Docker ou sans l'image, les tests d'intégration sont ignorés.

Lancer uniquement les tests rapides : uv run pytest -m "not integration"
"""

import shutil
import subprocess
import time
import uuid
from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from energy_briefing import db
from energy_briefing.config import settings

IMAGE = "questdb/questdb:10.2.0"
READER = ("reader", "reader-test")


def _override(**values) -> dict:
    """Modifie les réglages (dataclass figée) et renvoie les anciennes valeurs."""
    old = {name: getattr(settings, name) for name in values}
    for name, value in values.items():
        object.__setattr__(settings, name, value)
    return old


def _docker_ready() -> bool:
    if not shutil.which("docker"):
        return False
    probe = subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True)
    return probe.returncode == 0


def _port(container: str, inner: int) -> int:
    out = subprocess.run(
        ["docker", "port", container, str(inner)], capture_output=True, text=True, check=True
    )
    return int(out.stdout.splitlines()[0].rsplit(":", 1)[1])


@pytest.fixture(scope="session")
def questdb():
    if not _docker_ready():
        pytest.skip(f"Docker ou l'image {IMAGE} absents : tests d'intégration ignorés")
    name = f"energy-test-{uuid.uuid4().hex[:8]}"
    subprocess.run(
        [
            "docker", "run", "-d", "--rm", "--name", name,
            "-p", "127.0.0.1::9000", "-p", "127.0.0.1::8812",
            "-e", "QDB_PG_READONLY_USER_ENABLED=true",
            "-e", f"QDB_PG_READONLY_USER={READER[0]}",
            "-e", f"QDB_PG_READONLY_PASSWORD={READER[1]}",
            "-e", "QDB_TELEMETRY_ENABLED=false",
            "-e", "QDB_QUERY_TIMEOUT=3s",  # court, pour tester le plafond côté serveur
            IMAGE,
        ],
        check=True,
        capture_output=True,
    )  # fmt: skip
    old = {}
    try:
        old = _override(
            qdb_host="127.0.0.1",
            qdb_http_port=_port(name, 9000),
            qdb_pg_port=_port(name, 8812),
            qdb_admin_user="admin",
            qdb_admin_password="quest",
            qdb_readonly_user=READER[0],
            qdb_readonly_password=READER[1],
        )
        deadline = time.monotonic() + 60
        while True:
            try:
                db.query("SELECT 1", admin=True)
                break
            except psycopg.OperationalError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.5)
        yield name
    finally:
        _override(**old)
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)


@pytest.fixture
def qdb(questdb):
    """Base vide et migrée, réglages par défaut (sans clé, TTF non publié)."""
    drop_all()
    db.migrate()
    old = _override(
        power_zones=("FR", "DE"),
        storage_countries=("FR", "DE", "EU"),
        publish_ttf=False,
        publish_etf=False,  # comme en production (le .env local peut dire true)
        coingecko_api_key="",
        entsoe_token="",
        agsi_key="",
        qdb_statement_timeout_ms=10_000,
        api_cache_ttl_s=0,  # chaque test relit la base
    )
    yield
    _override(**old)


@pytest.fixture
def override():
    """Modifie des réglages le temps d'un test : override(publish_ttf=True)."""
    saved: dict = {}

    def apply(**values):
        for name, value in _override(**values).items():
            saved.setdefault(name, value)

    yield apply
    _override(**saved)


@pytest.fixture(autouse=True)
def offline_markets(monkeypatch):
    """Aucun test ne télécharge le cours du bitcoin ni des ETF : réponses vides par défaut
    (un test qui en a besoin remplace ces fonctions à son tour)."""
    from energy_briefing.sources import coingecko, eu_cereals, yahoo_etf

    monkeypatch.setattr(coingecko, "fetch", lambda *a, **k: [])
    monkeypatch.setattr(yahoo_etf, "fetch", lambda *a, **k: [])
    monkeypatch.setattr(eu_cereals, "fetch", lambda *a, **k: [])


def wait_views(timeout: float = 10) -> None:
    """Attend que les vues matérialisées aient intégré les dernières écritures de leur table."""
    wait_applied(timeout)
    deadline = time.monotonic() + timeout
    while True:
        rows = db.query(
            "SELECT view_name, view_status, refresh_base_table_txn, base_table_txn "
            "FROM materialized_views()",
            admin=True,
        )
        if all(r["refresh_base_table_txn"] >= r["base_table_txn"] for r in rows):
            wait_applied(timeout)  # la vue est elle-même une table WAL
            return
        assert time.monotonic() < deadline, f"vues non rafraîchies : {rows}"
        time.sleep(0.05)


def drop_all() -> None:
    """Supprime toutes les tables : les vues matérialisées d'abord (DROP TABLE les refuse)."""
    rows = db.query("SELECT table_name, matView FROM tables() ORDER BY matView DESC", admin=True)
    for row in rows:
        kind = "MATERIALIZED VIEW" if row["matView"] else "TABLE"
        db.query(f'DROP {kind} "{row["table_name"]}"', admin=True)


def wait_applied(timeout: float = 10) -> None:
    """Attend que QuestDB ait appliqué toutes les écritures en attente.

    Les tables WAL reçoivent les écritures dans un journal, puis les appliquent en différé
    (quelques millisecondes) : sans cette attente, une lecture juste après une écriture
    pourrait ne pas encore la voir.
    """
    deadline = time.monotonic() + timeout
    while True:
        rows = db.query(
            "SELECT name, writerTxn, sequencerTxn, suspended FROM wal_tables()", admin=True
        )
        if all(r["writerTxn"] >= r["sequencerTxn"] for r in rows):
            return
        assert not any(r["suspended"] for r in rows), f"table WAL suspendue : {rows}"
        assert time.monotonic() < deadline, f"écritures non appliquées : {rows}"
        time.sleep(0.05)


def write(table: str, rows: list[dict], symbols: tuple[str, ...]) -> int:
    count = db.write_rows(table, rows, symbols=symbols)
    wait_applied()
    return count


def price_rows(zone: str, start_utc: datetime, prices: list[float], step_minutes: int = 60):
    """Prix consécutifs à partir de start_utc (UTC aware), au pas donné."""
    step = timedelta(minutes=step_minutes)
    return [
        {"ts": start_utc + i * step, "zone": zone, "price_eur_mwh": p, "source": "test"}
        for i, p in enumerate(prices)
    ]


def paris_midnight(day) -> datetime:
    from energy_briefing.facts import paris_midnight_utc

    return paris_midnight_utc(day).replace(tzinfo=UTC)


def pytest_collection_modifyitems(items):
    for item in items:
        if "qdb" in getattr(item, "fixturenames", ()):
            item.add_marker(pytest.mark.integration)
