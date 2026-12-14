"""Archive Parquet des flux bitcoin : les journées passées passent au format colonne compressé.

QuestDB range chaque journée (partition) dans son format natif, rapide à écrire. Une fois la
journée terminée, on la convertit en Parquet, le format ouvert de l'écosystème big data :
- plus compact sur disque (compression par colonne) ;
- lisible directement par d'autres outils libres (DuckDB, Spark, Polars, pandas) ;
- toujours interrogeable en SQL dans QuestDB, comme avant.

On garde au format natif les deux dernières journées : une transaction en retard (renvoyée
après une reconnexion) peut encore y être écrite. La suppression des journées trop anciennes
reste l'affaire du TTL de chaque table (migrations.py).
"""

from datetime import date, timedelta

from energy_briefing import db

TABLES = ("crypto_trades", "crypto_quotes")
KEEP_NATIVE_DAYS = 2


def to_parquet(today: date) -> int:
    """Convertit les journées closes de plus de KEEP_NATIVE_DAYS jours ; renvoie leur nombre."""
    cutoff = (today - timedelta(days=KEEP_NATIVE_DAYS)).isoformat()
    converted = 0
    for table in TABLES:  # noms écrits dans le code : littéraux sans risque d'injection
        pending = db.query(
            f"SELECT count() n FROM table_partitions('{table}') "
            "WHERE NOT isParquet AND NOT active AND maxTimestamp < %s",
            (cutoff,),
            admin=True,
        )
        n = pending[0]["n"] if pending else 0
        if n:
            db.query(
                f"ALTER TABLE {table} CONVERT PARTITION TO PARQUET WHERE ts < '{cutoff}'",
                admin=True,
            )
            converted += n
    return converted


def storage_stats() -> dict:
    """Lignes et journées gardées par les tables du flux (dont journées en Parquet).

    Pas de taille sur disque : celle de la journée en cours est l'espace réservé d'avance
    par QuestDB (plus de 100 Mo pour quelques milliers de lignes), trompeuse.
    """
    stats = {}
    for table in TABLES:
        rows = db.query(
            f"SELECT count() partitions, sum(numRows) num_rows, "
            f"sum(CASE WHEN isParquet THEN 1 ELSE 0 END) parquet "
            f"FROM table_partitions('{table}')"
        )
        r = rows[0] if rows else {}
        stats[table] = {
            "rows": int(r.get("num_rows") or 0),
            "days": int(r.get("partitions") or 0),
            "parquet_days": int(r.get("parquet") or 0),
        }
    return stats
