"""Ingestion : appelle chaque source et écrit le résultat dans QuestDB.

Une source en panne (API indisponible, clé absente) n'empêche pas les autres :
chaque étape est isolée et le rapport final dit ce qui a marché.

Chaque étape est aussi notée dans la table ingest_runs (source, période, lignes écrites,
durée, statut, erreur), dès qu'elle se termine : un backfill interrompu laisse la trace des
tranches déjà chargées. C'est la base de `energy status`, de `--resume` et de l'indicateur
de fraîcheur du site.

Les dates sont celles de Paris (paris_today) : à 0 h 30 à Paris, la machine en UTC est
encore la veille, et le prix du lendemain serait demandé un jour trop tôt.
"""

import sys
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta

from energy_briefing import archive, db
from energy_briefing.config import settings
from energy_briefing.facts import paris_today
from energy_briefing.sources import (
    agsi,
    coingecko,
    energy_charts,
    entsoe,
    eu_cereals,
    insee,
    news,
    yahoo_etf,
    yahoo_ttf,
)

OK, PARTIAL, ERROR, SKIPPED = "ok", "partial", "error", "skipped"


def _midnight(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=UTC)


class Journal:
    """Exécute les étapes d'une commande et les enregistre dans ingest_runs."""

    def __init__(self, command: str, log: Callable[[str], None] | None = None) -> None:
        self.command = command
        self.log = log
        self.entries: list[dict] = []

    def step(
        self, dataset: str, source: str, first: date, last: date, func: Callable[[], object]
    ) -> dict:
        """func renvoie le nombre de lignes écrites, ou (lignes, message) pour un succès partiel.

        Une exception est notée en erreur, sans interrompre la commande.
        """
        started = datetime.now(UTC)
        clock = time.perf_counter()
        rows, status, message = 0, OK, ""
        try:
            result = func()
            if isinstance(result, tuple):
                rows, message = result
                status = PARTIAL if message else OK
            else:
                rows = result
        except Exception as exc:  # noqa: BLE001 - on veut continuer quoi qu'il arrive
            status, message = ERROR, f"{type(exc).__name__} : {exc}"
        return self._record(started, clock, dataset, source, first, last, rows, status, message)

    def skip(self, dataset: str, source: str, first: date, last: date, reason: str) -> dict:
        started = datetime.now(UTC)
        return self._record(
            started, time.perf_counter(), dataset, source, first, last, 0, SKIPPED, reason
        )

    def _record(self, started, clock, dataset, source, first, last, rows, status, message):
        entry = {
            "ts": started,
            "command": self.command,
            "dataset": dataset,
            "source": source,
            "period_start": _midnight(first),
            "period_end": _midnight(last),
            "rows_written": rows,
            "duration_s": round(time.perf_counter() - clock, 3),
            "status": status,
            "message": message[:2000] or None,
        }
        self.entries.append(entry)
        try:
            db.write_rows(
                "ingest_runs", [entry], symbols=("command", "dataset", "source", "status")
            )
        except Exception as exc:  # noqa: BLE001 - le journal ne doit pas bloquer l'ingestion
            print(f"journal ingest_runs non écrit : {exc}", file=sys.stderr)
        if self.log:
            self.log(format_entry(entry))
        return entry

    @property
    def failed(self) -> bool:
        return any(e["status"] == ERROR for e in self.entries)


def format_entry(entry: dict) -> str:
    period = f"{entry['period_start']:%Y-%m-%d} -> {entry['period_end']:%Y-%m-%d}"
    line = f"{entry['dataset']:<12} {period}  {entry['status']:<7} {entry['rows_written']:>7}"
    return f"{line}  {entry['message']}" if entry["message"] else line


def _power_source() -> str:
    return entsoe.SOURCE if settings.entsoe_token else energy_charts.SOURCE


def _fetch_power(zone: str, first: date, last: date) -> list[dict]:
    if settings.entsoe_token:
        return entsoe.fetch(zone, first, last, settings.entsoe_token)
    return energy_charts.fetch(zone, first, last)


def _bitcoin_daily(journal: "Journal", first: date, last: date) -> None:
    """Cours quotidien du bitcoin (CoinGecko), en euros et en dollars : un an au plus."""
    days = min((last - first).days + 1, coingecko.MAX_DAYS)
    for currency in ("EUR", "USD"):

        def daily(currency=currency):
            rows = coingecko.fetch(days, currency, api_key=settings.coingecko_api_key)
            return db.write_rows("crypto_daily", rows, symbols=("asset", "currency", "source"))

        journal.step(
            f"btc_{currency}", coingecko.SOURCE, last - timedelta(days=days - 1), last, daily
        )


def _etfs(journal: "Journal", first: date, last: date) -> None:
    """Clôtures des ETF et de l'or (Yahoo, non redistribuable) : seulement si
    PUBLISH_ETF=true."""
    if not settings.publish_etf:
        return
    for symbol, _, _ in yahoo_etf.ETFS:

        def closes(symbol=symbol):
            rows = yahoo_etf.fetch(symbol, first, last)
            return db.write_rows("etf_prices", rows, symbols=("symbol", "currency", "source"))

        journal.step(f"etf_{symbol}", yahoo_etf.SOURCE, first, last, closes)
    # L'or vient de la même source, sous le même réglage.
    for symbol, _ in yahoo_etf.COMMODITIES:

        def commodity(symbol=symbol):
            rows = yahoo_etf.fetch(symbol, first, last)
            return db.write_rows("commodity_prices", rows, symbols=("symbol", "currency", "source"))

        journal.step(f"commodity_{symbol}", yahoo_etf.SOURCE, first, last, commodity)


def _cereals(journal: "Journal", first: date, last: date) -> None:
    def prices():
        rows = eu_cereals.fetch(first, last)
        return db.write_rows("cereal_prices", rows, symbols=("product", "market", "source"))

    journal.step("cereals_FR", eu_cereals.SOURCE, first, last, prices)


def run(days: int = 10, today: date | None = None, log=None) -> Journal:
    """Charge les `days` derniers jours (et les prix de demain s'ils sont publiés)."""
    today = today or paris_today()
    start = today - timedelta(days=days)
    tomorrow = today + timedelta(days=1)
    db.migrate(log=log)
    journal = Journal("ingest", log)

    for zone in settings.power_zones:

        def power(zone=zone):
            rows = _fetch_power(zone, start, tomorrow)
            return db.write_rows("power_prices", rows, symbols=("zone", "source"))

        journal.step(f"power_{zone}", _power_source(), start, tomorrow, power)

    if settings.publish_ttf:  # Yahoo : non redistribuable, téléchargé en local seulement
        journal.step(
            "ttf",
            yahoo_ttf.SOURCE,
            start,
            today,
            lambda: db.write_rows(
                "gas_prices", yahoo_ttf.fetch(start, today), symbols=("contract", "source")
            ),
        )

    # TTF mensuel de l'Insee : toute la série à chaque fois (40 Ko), dédupliquée à l'écriture.
    journal.step(
        "ttf_monthly",
        insee.SOURCE,
        start,
        today,
        lambda: db.write_rows("gas_prices_monthly", insee.fetch(None), symbols=("hub", "source")),
    )

    for country in settings.storage_countries:
        if not settings.agsi_key:
            journal.skip(f"storage_{country}", agsi.SOURCE, start, today, "pas de clé AGSI_API_KEY")
            continue

        def storage(country=country):
            rows = agsi.fetch(country, start, today, settings.agsi_key)
            # La même semaine l'an dernier : la comparaison la plus suivie pour les stockages.
            last_year = today - timedelta(days=365)
            rows += agsi.fetch(country, last_year - timedelta(days=7), last_year, settings.agsi_key)
            return db.write_rows("gas_storage", rows, symbols=("country", "source"))

        journal.step(f"storage_{country}", agsi.SOURCE, start, today, storage)

    def articles():
        rows, errors = news.fetch(skip=settings.news_skip_feeds)
        if not rows and errors:
            raise RuntimeError("; ".join(errors))
        return db.write_rows("news", rows, symbols=("source", "lang")), "; ".join(errors)

    journal.step("news", news.SOURCE, today, today, articles)

    _bitcoin_daily(journal, start, today)
    _etfs(journal, start, today)
    # Une année de courbe dès la première ingestion, même sans backfill explicite.
    _cereals(journal, today - timedelta(days=400), today)
    # Journées closes du flux bitcoin -> Parquet (lignes écrites = journées converties).
    journal.step("parquet", "questdb", today, today, lambda: archive.to_parquet(today))
    return journal


def _years(start: date, end: date):
    """Découpe [start, end] en années civiles (et coupe au changement de zone allemande).

    Une année par requête : Energy-Charts limite le nombre de requêtes, pas leur taille.
    """
    current = start
    while current <= end:
        stop = min(date(current.year, 12, 31), end)
        cut = energy_charts.DE_AT_LU_UNTIL
        if current <= cut < stop:
            yield current, cut
            current = cut + timedelta(days=1)
        yield current, stop
        current = date(current.year + 1, 1, 1)


def backfill(since: date, today: date | None = None, log=print) -> Journal:
    """Charge tout l'historique depuis `since`, tranche par tranche (rejouable sans doublon).

    Une tranche en échec est notée dans ingest_runs et n'arrête pas les suivantes.
    """
    today = today or paris_today()
    db.migrate(log=log)
    journal = Journal("backfill", log)

    for zone in settings.power_zones:
        for first, last in _years(since, today):

            def power(zone=zone, first=first, last=last):
                rows = _fetch_power(zone, first, last)
                return db.write_rows("power_prices", rows, symbols=("zone", "source"))

            journal.step(f"power_{zone}", _power_source(), first, last, power)

    if settings.publish_ttf:  # Yahoo : non redistribuable, téléchargé en local seulement
        journal.step(
            "ttf",
            yahoo_ttf.SOURCE,
            since,
            today,
            lambda: db.write_rows(
                "gas_prices", yahoo_ttf.fetch(since, today), symbols=("contract", "source")
            ),
        )

    # TTF mensuel de l'Insee : toute la série à chaque fois (40 Ko), dédupliquée à l'écriture.
    journal.step(
        "ttf_monthly",
        insee.SOURCE,
        since,
        today,
        lambda: db.write_rows("gas_prices_monthly", insee.fetch(since), symbols=("hub", "source")),
    )

    for country in settings.storage_countries:
        if not settings.agsi_key:
            journal.skip(f"storage_{country}", agsi.SOURCE, since, today, "pas de clé AGSI_API_KEY")
            continue
        first = since
        while first <= today:  # l'API renvoie au plus 300 jours par page
            last = min(first + timedelta(days=299), today)

            def storage(country=country, first=first, last=last):
                rows = agsi.fetch(country, first, last, settings.agsi_key)
                return db.write_rows("gas_storage", rows, symbols=("country", "source"))

            journal.step(f"storage_{country}", agsi.SOURCE, first, last, storage)
            first = last + timedelta(days=1)

    _bitcoin_daily(journal, today - timedelta(days=coingecko.MAX_DAYS), today)
    _etfs(journal, since, today)
    for first, last in _years(since, today):
        _cereals(journal, first, last)
    return journal
