"""Sauvegarde et restauration des données qu'on ne peut pas recharger depuis les sources.

Les prix et les stockages se rechargent en 5 minutes depuis les API publiques
(`energy backfill`) : inutile de les sauvegarder. Ce qui est perdu sans sauvegarde :
- briefings : les points du jour rédigés, avec leurs faits sources ;
- news : les flux RSS ne gardent que quelques jours d'articles ;
- ingest_runs : l'historique des ingestions.

Format : un fichier JSON Lines compressé par table (une ligne JSON par ligne de table),
dans un dossier par date. Quelques Mo : copiable n'importe où, lisible sans QuestDB.

Restauration : `energy restore <dossier>` après `energy backfill`. Les types (horodatages,
SYMBOL) sont relus dans le schéma de la base, et la déduplication rend l'opération rejouable.
"""

import gzip
import json
import shutil
from datetime import UTC, datetime
from pathlib import Path

from energy_briefing import db
from energy_briefing.facts import paris_today

TABLES = ("briefings", "news", "ingest_runs")


def _column_types(table: str) -> dict[str, str]:
    # Noms de tables écrits dans le code (TABLES) : littéral sans risque d'injection.
    rows = db.query(f"SELECT \"column\", type FROM table_columns('{table}')", admin=True)
    return {r["column"]: r["type"] for r in rows}


def export(root: Path, keep: int = 14, log=print) -> Path:
    """Écrit la sauvegarde du jour dans root/AAAA-MM-JJ/ et garde les `keep` plus récentes."""
    target = root / paris_today().isoformat()
    target.mkdir(parents=True, exist_ok=True)
    for table in TABLES:
        rows = db.query(f"SELECT * FROM {table}", admin=True)
        with gzip.open(target / f"{table}.jsonl.gz", "wt", encoding="utf-8") as out:
            for row in rows:
                out.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
        log(f"{table} : {len(rows)} lignes")
    for old in sorted(p for p in root.iterdir() if p.is_dir())[:-keep]:
        shutil.rmtree(old)
    return target


def _parse(value, column_type: str):
    if value is None or column_type != "TIMESTAMP":
        return value
    # QuestDB rend des horodatages UTC sans fuseau ; l'écriture ILP attend un fuseau.
    return datetime.fromisoformat(value).replace(tzinfo=UTC)


def restore(source: Path, log=print) -> dict[str, int]:
    db.migrate(log=log)
    counts = {}
    for table in TABLES:
        path = source / f"{table}.jsonl.gz"
        if not path.exists():
            log(f"{table} : absent de la sauvegarde")
            continue
        types = _column_types(table)
        symbols = tuple(c for c, t in types.items() if t == "SYMBOL")
        with gzip.open(path, "rt", encoding="utf-8") as lines:
            rows = [
                {k: _parse(v, types.get(k, "")) for k, v in json.loads(line).items()}
                for line in lines
            ]
        counts[table] = db.write_rows(table, rows, symbols=symbols)
        log(f"{table} : {counts[table]} lignes restaurées")
    return counts
