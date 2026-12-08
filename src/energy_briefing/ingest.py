"""Ingestion : appelle chaque source et écrit le résultat dans QuestDB.

Une source en panne (API indisponible, clé absente) n'empêche pas les autres :
chaque étape est isolée et le rapport final dit ce qui a marché.
"""

from datetime import date, timedelta

from energy_briefing import db
from energy_briefing.config import settings
from energy_briefing.sources import agsi, energy_charts, entsoe, news, yahoo_ttf


def _step(report: dict, name: str, func) -> None:
    try:
        report[name] = func()
    except Exception as exc:  # noqa: BLE001 - on veut continuer quoi qu'il arrive
        report[name] = f"ERREUR {type(exc).__name__} : {exc}"


def run(days: int = 10, today: date | None = None) -> dict:
    """Charge les `days` derniers jours (et les prix de demain s'ils sont publiés)."""
    today = today or date.today()
    start = today - timedelta(days=days)
    tomorrow = today + timedelta(days=1)
    db.create_schema()
    report: dict[str, object] = {}

    for zone in settings.power_zones:
        if settings.entsoe_token:

            def power(zone=zone):
                rows = entsoe.fetch(zone, start, tomorrow, settings.entsoe_token)
                return db.write_rows("power_prices", rows, symbols=("zone", "source"))
        else:

            def power(zone=zone):
                rows = energy_charts.fetch(zone, start, tomorrow)
                return db.write_rows("power_prices", rows, symbols=("zone", "source"))

        _step(report, f"électricité {zone}", power)

    _step(
        report,
        "gaz TTF",
        lambda: db.write_rows("gas_prices", yahoo_ttf.fetch(days), symbols=("contract", "source")),
    )

    for country in settings.storage_countries:
        if not settings.agsi_key:
            report[f"stockage {country}"] = "ignoré : pas de clé AGSI_API_KEY"
            continue

        def storage(country=country):
            rows = agsi.fetch(country, start, today, settings.agsi_key)
            # La même semaine l'an dernier : la comparaison la plus suivie pour les stockages.
            last_year = today - timedelta(days=365)
            rows += agsi.fetch(country, last_year - timedelta(days=7), last_year, settings.agsi_key)
            return db.write_rows("gas_storage", rows, symbols=("country", "source"))

        _step(report, f"stockage {country}", storage)

    def articles():
        rows, errors = news.fetch()
        written = db.write_rows("news", rows, symbols=("source",))
        return f"{written} (erreurs : {'; '.join(errors)})" if errors else written

    _step(report, "actualités", articles)
    return report
