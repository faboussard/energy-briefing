"""Accès à QuestDB : schéma, écriture (protocole ILP) et lecture (protocole PostgreSQL).

QuestDB parle trois langages :
- HTTP/ILP (port 9000) pour écrire vite des lignes horodatées ;
- PostgreSQL (port 8812) pour lire en SQL, avec n'importe quel client Postgres ;
- une console web sur http://127.0.0.1:9000 pour explorer à la main.

Chaque table a un timestamp désigné (TIMESTAMP(ts)) et une clé de déduplication
(DEDUP UPSERT KEYS) : relancer l'ingestion sur la même période remplace les lignes
au lieu de les dupliquer. L'ingestion est donc idempotente.

Le schéma est décrit dans migrations.py et appliqué par migrate().

Chaque connexion fixe un délai maximal par requête (statement_timeout) : au-delà, QuestDB
interrompt la requête et renvoie une erreur, au lieu de rester saturé.
"""

from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import datetime

import psycopg
from questdb import Sender

from energy_briefing.config import settings
from energy_briefing.migrations import BOOKKEEPING, MIGRATIONS, AddColumn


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
        connect_timeout=settings.qdb_connect_timeout_s,
        # Paramètre de session PostgreSQL, respecté par QuestDB (« timeout, query aborted »).
        options=f"-c statement_timeout={settings.qdb_statement_timeout_ms}",
    )


def migrate(replay: bool = False, log=None) -> list[int]:
    """Applique les migrations absentes de schema_migrations ; renvoie leurs numéros.

    replay=True rejoue aussi les migrations déjà faites (leurs instructions sont rejouables) :
    utile après un DROP TABLE, pour recréer la table supprimée.
    """
    applied: list[int] = []
    with _connect(admin=True) as con:
        con.execute(BOOKKEEPING)
        done = {row[0] for row in con.execute("SELECT version FROM schema_migrations")}
        for version, name, statements in MIGRATIONS:
            if version in done and not replay:
                continue
            for step in statements:
                if isinstance(step, AddColumn):
                    # Noms écrits dans le code (pas de saisie extérieure) : littéraux sans risque.
                    existing = con.execute(f"SELECT \"column\" FROM table_columns('{step.table}')")
                    if step.column in {row[0] for row in existing}:
                        continue
                    step = f"ALTER TABLE {step.table} ADD COLUMN {step.column} {step.type}"
                con.execute(step)
            if version in done:
                continue
            # Enregistrée seulement une fois toutes ses instructions passées.
            con.execute("INSERT INTO schema_migrations VALUES (%s, %s, now())", (version, name))
            applied.append(version)
            if log:
                log(f"migration {version} appliquée : {name}")
    return applied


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
