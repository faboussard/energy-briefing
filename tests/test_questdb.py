"""Tests d'intégration de la base : migrations, idempotence, permissions, délais, journal.

Sur un QuestDB jetable (voir conftest.py). Docker et l'image questdb/questdb:10.2.0 requis.
"""

from datetime import UTC, date, datetime
from pathlib import Path

import psycopg
import pytest
from conftest import price_rows, wait_applied, write

from energy_briefing import db, ingest, migrations

TABLES = {
    "power_prices",
    "gas_prices",
    "gas_prices_monthly",
    "gas_storage",
    "news",
    "briefings",
    "ingest_runs",
}


def table_names() -> set[str]:
    return {r["table_name"] for r in db.query("SELECT table_name FROM tables()")}


def columns(table: str) -> set[str]:
    return {r["column"] for r in db.query(f"SELECT \"column\" FROM table_columns('{table}')")}


# --- Migrations ---------------------------------------------------------------------------


def test_migrations_create_every_table_once(qdb):
    assert TABLES | {"schema_migrations"} <= table_names()
    versions = [r["version"] for r in db.query("SELECT version FROM schema_migrations")]
    assert sorted(versions) == [m[0] for m in migrations.MIGRATIONS]
    assert db.migrate() == []  # relancer ne refait rien


def test_migrations_on_a_database_created_before_migrations(qdb):
    """Base de dev d'avant la phase 2 : tables présentes, pas de schema_migrations."""
    db.query("DROP TABLE schema_migrations", admin=True)
    db.query("DROP TABLE ingest_runs", admin=True)
    write("power_prices", price_rows("FR", datetime(2026, 1, 1, tzinfo=UTC), [50.0]), ("zone",))

    assert db.migrate() == [m[0] for m in migrations.MIGRATIONS]  # toutes rejouées
    assert "ingest_runs" in table_names()
    assert db.query("SELECT count() n FROM power_prices")[0]["n"] == 1  # données conservées


def test_new_migration_adds_a_column_without_losing_data(qdb, monkeypatch):
    write("power_prices", price_rows("FR", datetime(2026, 1, 1, tzinfo=UTC), [50.0]), ("zone",))
    added = (99, "test", [migrations.AddColumn("power_prices", "volume_mwh", "DOUBLE")])
    monkeypatch.setattr(db, "MIGRATIONS", [*migrations.MIGRATIONS, added])

    assert db.migrate() == [99]
    wait_applied()
    assert "volume_mwh" in columns("power_prices")
    assert db.query("SELECT price_eur_mwh FROM power_prices")[0]["price_eur_mwh"] == 50.0
    assert db.migrate(replay=True) == []  # rejouable : la colonne existe, rien à faire


def test_replay_recreates_a_dropped_table(qdb):
    db.query("DROP TABLE news", admin=True)
    assert db.migrate() == []  # migration 1 déjà notée : la table n'est pas recréée...
    assert "news" not in table_names()
    db.migrate(replay=True)  # ... sauf en rejouant
    assert "news" in table_names()


# --- Écriture : idempotence et corrections ------------------------------------------------


def test_ingesting_twice_writes_the_same_rows(qdb):
    rows = price_rows("FR", datetime(2026, 3, 1, tzinfo=UTC), [40.0, 41.0, 42.0])
    write("power_prices", rows, ("zone", "source"))
    write("power_prices", rows, ("zone", "source"))
    assert db.query("SELECT count() n FROM power_prices")[0]["n"] == 3


def test_historical_correction_overwrites_the_old_value(qdb):
    ts = datetime(2026, 3, 1, 12, tzinfo=UTC)
    write("power_prices", price_rows("FR", ts, [40.0]), ("zone", "source"))
    write("power_prices", price_rows("FR", ts, [44.5]), ("zone", "source"))  # valeur corrigée
    write("power_prices", price_rows("DE", ts, [60.0]), ("zone", "source"))  # autre zone

    rows = db.query("SELECT zone, price_eur_mwh FROM power_prices ORDER BY zone")
    assert [(r["zone"], r["price_eur_mwh"]) for r in rows] == [("DE", 60.0), ("FR", 44.5)]


# --- Permissions de l'utilisateur en lecture seule -----------------------------------------


DENIED = "Write permission denied"


@pytest.mark.parametrize(
    ("statement", "error"),
    [
        ("INSERT INTO power_prices VALUES ('2026-01-01', 'FR', 1.0, 'x')", DENIED),
        ("UPDATE power_prices SET price_eur_mwh = 0", DENIED),
        ("ALTER TABLE power_prices ADD COLUMN pirate INT", DENIED),
        ("DROP TABLE power_prices", DENIED),
        ("TRUNCATE TABLE power_prices", DENIED),
        ("CREATE TABLE pirate (x INT)", DENIED),
        ("INSERT INTO schema_migrations VALUES (100, 'x', now())", DENIED),
        # QuestDB n'a pas de DELETE : refusé dès l'analyse de la requête, quel que soit le rôle.
        ("DELETE FROM power_prices", "unexpected token"),
    ],
)
def test_reader_cannot_modify_anything(qdb, statement, error):
    write("power_prices", price_rows("FR", datetime(2026, 1, 1, tzinfo=UTC), [50.0]), ("zone",))
    with pytest.raises(psycopg.Error, match=error):
        db.query(statement)
    wait_applied()
    assert db.query("SELECT price_eur_mwh FROM power_prices")[0]["price_eur_mwh"] == 50.0
    assert "pirate" not in table_names()
    assert "pirate" not in columns("power_prices")


def test_reader_can_read(qdb):
    assert db.query("SELECT count() n FROM power_prices") == [{"n": 0}]


# --- Délais -------------------------------------------------------------------------------


def test_heavy_query_is_aborted_by_the_statement_timeout(qdb, override):
    override(qdb_statement_timeout_ms=500)
    started = datetime.now()
    with pytest.raises(psycopg.Error, match="timeout"):
        db.query("SELECT sum(rnd_double()) FROM long_sequence(50000000000)")
    assert (datetime.now() - started).total_seconds() < 5


def test_server_side_query_timeout(qdb, override):
    """Plafond de QuestDB (QDB_QUERY_TIMEOUT=3s dans le conteneur de test), même si le
    client demande plus."""
    override(qdb_statement_timeout_ms=0)  # 0 : pas de délai côté client
    started = datetime.now()
    with pytest.raises(psycopg.Error, match="timeout"):
        db.query("SELECT sum(rnd_double()) FROM long_sequence(50000000000)")
    assert 2 < (datetime.now() - started).total_seconds() < 10


# --- Journal d'ingestion ------------------------------------------------------------------


def insee_offline(since=None):
    return ingest.insee.parse((Path(__file__).parent / "fixtures" / "insee_ttf.xml").read_bytes())


def fake_power(zone, first, last):
    return price_rows(zone, datetime(first.year, first.month, first.day, tzinfo=UTC), [50.0] * 24)


def test_ingest_run_records_every_step(qdb, monkeypatch, override):
    override(storage_countries=("FR",), publish_ttf=True)  # TTF Yahoo : en local seulement
    monkeypatch.setattr(ingest.energy_charts, "fetch", fake_power)

    def yahoo_down(start, end):
        raise RuntimeError("Yahoo indisponible")

    monkeypatch.setattr(ingest.yahoo_ttf, "fetch", yahoo_down)
    news_row = {
        "ts": datetime(2026, 12, 8, 6, tzinfo=UTC),
        "source": "Test",
        "lang": "fr",
        "title": "Titre",
        "link": "https://example.org/a",
        "summary": "Résumé",
    }
    monkeypatch.setattr(ingest.news, "fetch", lambda skip: ([news_row], ["Flux B : 403"]))
    monkeypatch.setattr(ingest.insee, "fetch", insee_offline)

    journal = ingest.run(days=3, today=date(2026, 12, 8))
    wait_applied()

    assert journal.failed
    rows = db.query(
        "SELECT command, dataset, source, period_start, period_end, rows_written, status, message "
        "FROM ingest_runs ORDER BY ts"
    )
    by_dataset = {r["dataset"]: r for r in rows}
    assert list(by_dataset) == [
        "power_FR",
        "power_DE",
        "ttf",
        "ttf_monthly",
        "storage_FR",
        "news",
        "btc_EUR",
        "btc_USD",
        "cereals_FR",
        "parquet",  # ETF absents : PUBLISH_ETF=false par défaut
    ]
    assert {r["command"] for r in rows} == {"ingest"}

    power = by_dataset["power_FR"]
    assert (power["status"], power["rows_written"], power["source"]) == ("ok", 24, "energy-charts")
    # période demandée : 3 jours avant aujourd'hui (Paris) jusqu'à demain
    assert power["period_start"] == datetime(2026, 12, 5)
    assert power["period_end"] == datetime(2026, 12, 9)

    assert by_dataset["ttf"]["status"] == "error"
    assert "Yahoo indisponible" in by_dataset["ttf"]["message"]
    assert by_dataset["storage_FR"]["status"] == "skipped"  # pas de clé AGSI
    assert (by_dataset["news"]["status"], by_dataset["news"]["message"]) == (
        "partial",
        "Flux B : 403",
    )
    assert db.query("SELECT count() n FROM power_prices")[0]["n"] == 48  # FR et DE
    assert by_dataset["ttf_monthly"]["rows_written"] == 3  # fixture Insee : 3 mois + 1 vide


def test_ingest_uses_the_paris_date(qdb, monkeypatch):
    """La date par défaut est celle de Paris, pas celle de la machine."""
    asked = []
    monkeypatch.setattr(ingest, "paris_today", lambda: date(2026, 12, 8))
    monkeypatch.setattr(ingest.energy_charts, "fetch", lambda z, a, b: asked.append(b) or [])
    monkeypatch.setattr(ingest.yahoo_ttf, "fetch", lambda a, b: [])
    monkeypatch.setattr(ingest.news, "fetch", lambda: ([], []))
    monkeypatch.setattr(ingest.insee, "fetch", insee_offline)
    ingest.run(days=1)
    assert asked == [date(2026, 12, 9), date(2026, 12, 9)]  # demain, pour FR et DE


def test_backfill_continues_after_a_failed_chunk(qdb, monkeypatch, override):
    override(power_zones=("FR",))

    def flaky(zone, first, last):
        if first.year == 2016:
            raise RuntimeError("429 après 6 essais")
        return fake_power(zone, first, last)

    monkeypatch.setattr(ingest.energy_charts, "fetch", flaky)
    monkeypatch.setattr(ingest.yahoo_ttf, "fetch", lambda a, b: [])
    monkeypatch.setattr(ingest.insee, "fetch", insee_offline)
    journal = ingest.backfill(date(2015, 1, 1), today=date(2017, 6, 30), log=None)
    wait_applied()

    statuses = [
        (r["period_start"].year, r["status"])
        for r in db.query("SELECT period_start, status FROM ingest_runs WHERE dataset = 'power_FR'")
    ]
    assert statuses == [(2015, "ok"), (2016, "error"), (2017, "ok")]
    assert journal.failed


def test_unpublished_ttf_is_not_downloaded(qdb, monkeypatch):
    """PUBLISH_TTF=false (production) : Yahoo n'est même pas appelé."""

    def yahoo_called(a, b):
        raise AssertionError("Yahoo ne doit pas être appelé")

    monkeypatch.setattr(ingest.energy_charts, "fetch", fake_power)
    monkeypatch.setattr(ingest.yahoo_ttf, "fetch", yahoo_called)
    monkeypatch.setattr(ingest.news, "fetch", lambda: ([], []))
    monkeypatch.setattr(ingest.insee, "fetch", insee_offline)
    ingest.run(days=1, today=date(2026, 12, 8))
    ingest.backfill(date(2026, 1, 1), today=date(2026, 12, 8), log=None)
    wait_applied()
    datasets = {r["dataset"] for r in db.query("SELECT DISTINCT dataset FROM ingest_runs")}
    assert "ttf" not in datasets and "ttf_monthly" in datasets
