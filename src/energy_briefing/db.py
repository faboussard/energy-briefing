"""Accès à QuestDB : schéma, écriture (protocole ILP) et lecture (protocole PostgreSQL).

QuestDB parle trois langages :
- HTTP/ILP (port 9000) pour écrire vite des lignes horodatées ;
- PostgreSQL (port 8812) pour lire en SQL, avec n'importe quel client Postgres ;
- une console web sur http://127.0.0.1:9000 pour explorer à la main.

Chaque table a un timestamp désigné (TIMESTAMP(ts)) et une clé de déduplication
(DEDUP UPSERT KEYS) : relancer l'ingestion sur la même période remplace les lignes
au lieu de les dupliquer. L'ingestion est donc idempotente.
"""

from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import datetime

import psycopg
from questdb import Sender

from energy_briefing.config import settings

SCHEMA = [
    """
    CREATE TABLE IF NOT EXISTS power_prices (
        ts TIMESTAMP,
        zone SYMBOL,
        price_eur_mwh DOUBLE,
        source SYMBOL
    ) TIMESTAMP(ts) PARTITION BY MONTH WAL
    DEDUP UPSERT KEYS(ts, zone)
    """,
    """
    CREATE TABLE IF NOT EXISTS gas_prices (
        ts TIMESTAMP,
        contract SYMBOL,
        open DOUBLE,
        high DOUBLE,
        low DOUBLE,
        close DOUBLE,
        source SYMBOL
    ) TIMESTAMP(ts) PARTITION BY YEAR WAL
    DEDUP UPSERT KEYS(ts, contract)
    """,
    """
    CREATE TABLE IF NOT EXISTS gas_storage (
        ts TIMESTAMP,
        country SYMBOL,
        full_pct DOUBLE,
        gas_twh DOUBLE,
        injection_gwh DOUBLE,
        withdrawal_gwh DOUBLE,
        trend_pct DOUBLE,
        source SYMBOL
    ) TIMESTAMP(ts) PARTITION BY YEAR WAL
    DEDUP UPSERT KEYS(ts, country)
    """,
    """
    CREATE TABLE IF NOT EXISTS news (
        ts TIMESTAMP,
        source SYMBOL,
        lang SYMBOL,
        title VARCHAR,
        link VARCHAR,
        summary VARCHAR
    ) TIMESTAMP(ts) PARTITION BY MONTH WAL
    DEDUP UPSERT KEYS(ts, link)
    """,
    """
    CREATE TABLE IF NOT EXISTS briefings (
        ts TIMESTAMP,
        model SYMBOL,
        created_at TIMESTAMP,
        content VARCHAR,
        facts VARCHAR
    ) TIMESTAMP(ts) PARTITION BY YEAR WAL
    DEDUP UPSERT KEYS(ts)
    """,
]


def _connect(admin: bool) -> psycopg.Connection:
    user = settings.qdb_admin_user if admin else settings.qdb_readonly_user
    password = settings.qdb_admin_password if admin else settings.qdb_readonly_password
    return psycopg.connect(
        host=settings.qdb_host,
        port=settings.qdb_pg_port,
        user=user,
        password=password,
        dbname="qdb",
        autocommit=True,
    )


def create_schema() -> None:
    with _connect(admin=True) as con:
        for ddl in SCHEMA:
            con.execute(ddl)


@contextmanager
def sender() -> Iterator[Sender]:
    """Écrivain ILP sur HTTP : les lignes sont envoyées par lots, à la sortie du bloc."""
    conf = (
        f"http::addr={settings.qdb_host}:{settings.qdb_http_port};"
        f"username={settings.qdb_admin_user};password={settings.qdb_admin_password};"
    )
    with Sender.from_conf(conf) as s:
        yield s


def write_rows(table: str, rows: Iterable[dict], symbols: tuple[str, ...]) -> int:
    """Écrit des dicts {ts: datetime, colonne: valeur...} dans une table.

    symbols : les colonnes de type SYMBOL (texte répété, indexé : zone, pays, source...).
    Les valeurs None sont omises : QuestDB stocke alors NULL.
    """
    count = 0
    with sender() as s:
        for row in rows:
            row = dict(row)
            ts: datetime = row.pop("ts")
            sym = {k: row.pop(k) for k in symbols if row.get(k) is not None}
            cols = {k: v for k, v in row.items() if v is not None and k not in symbols}
            s.row(table, symbols=sym, columns=cols, at=ts)
            count += 1
    return count


def query(sql: str, params: tuple | list | None = None, *, admin: bool = False) -> list[dict]:
    """Requête SQL en lecture ; par défaut avec l'utilisateur en lecture seule."""
    with _connect(admin=admin) as con, con.cursor() as cur:
        cur.execute(sql, params)
        if cur.description is None:
            return []
        columns = [c.name for c in cur.description]
        return [dict(zip(columns, row, strict=True)) for row in cur.fetchall()]


@contextmanager
def readonly_cursor() -> Iterator[psycopg.Cursor]:
    with _connect(admin=False) as con, con.cursor() as cur:
        yield cur
