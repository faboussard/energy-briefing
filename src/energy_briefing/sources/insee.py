"""Prix du gaz TTF, moyenne mensuelle, publié par l'Insee (série 010767333).

« Gaz naturel TTF, contrats à terme à la première échéance aux Pays-Bas - ICE Futures Europe -
Prix en euros par mégawattheure » : moyenne sur le mois du contrat « mois suivant ».
Licence Ouverte 2.0 (Etalab) : republication autorisée, avec la mention « Source : Insee » et
la date de mise à jour. API SDMX sans clé ; l'Insee publie un mois vers la fin du mois suivant.

C'est le seul prix du TTF à la fois gratuit et clairement republiable (voir docs/PLAN.md) :
il remplace sur le site public le cours quotidien Yahoo, non redistribuable.
"""

import xml.etree.ElementTree as ET
from datetime import UTC, date, datetime

from energy_briefing.sources import http

SOURCE = "insee"
SERIES = "010767333"
URL = "https://api.insee.fr/series/BDM/data/SERIES_BDM/{series}"
HUB = "TTF"
ATTRIBUTION = "Insee, série 010767333 (TTF, ICE Futures Europe), Licence Ouverte 2.0"


def parse(xml: bytes | str) -> list[dict]:
    """Une ligne par mois : ts = 1er du mois à minuit UTC, price en €/MWh, updated = mise à jour."""
    root = ET.fromstring(xml)
    series = root.find(".//Series")
    if series is None:
        raise ValueError("Réponse Insee sans série")
    updated = datetime.fromisoformat(series.attrib["LAST_UPDATE"]).replace(tzinfo=UTC)
    rows = []
    for obs in series.findall("Obs"):
        value = obs.get("OBS_VALUE")
        if value in (None, "", "NaN"):  # mois sans valeur (série remplie depuis avril 2015)
            continue
        year, month = map(int, obs.attrib["TIME_PERIOD"].split("-"))
        rows.append(
            {
                "ts": datetime(year, month, 1, tzinfo=UTC),
                "hub": HUB,
                "price": float(value),
                "updated": updated,
                "source": SOURCE,
            }
        )
    return sorted(rows, key=lambda r: r["ts"])


def fetch(since: date | None = None) -> list[dict]:
    # 40 Ko pour toute la série : on la recharge en entier, la déduplication fait le reste.
    response = http.get(URL.format(series=SERIES), timeout=60, attempts=3, base_delay=5)
    rows = parse(response.content)
    if since:
        first = datetime(since.year, since.month, 1, tzinfo=UTC)
        rows = [r for r in rows if r["ts"] >= first]
    return rows
