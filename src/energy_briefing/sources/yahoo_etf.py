"""Cours de clôture des ETF suivis, via Yahoo Finance (même API que yahoo_ttf.py).

Donnée indicative. Les conditions de Yahoo interdisent la redistribution : comme pour le TTF,
le téléchargement et la publication dépendent d'un réglage (PUBLISH_ETF), coupé par défaut.
Stooq, piste gratuite étudiée, protège désormais ses fichiers par un test anti-robot.

Trois familles, pour relier la page aux autres rubriques du site :
- énergie : pétrole et gaz américains, énergies propres, uranium ;
- bitcoin : les deux plus gros ETF « spot » (adossés à des bitcoins détenus) ;
- grands indices : monde, États-Unis, France, Europe.
"""

from datetime import UTC, date, datetime, timedelta

from energy_briefing.sources import http
from energy_briefing.sources.yahoo_ttf import URL

SOURCE = "yahoo (indicatif)"

# (symbole Yahoo, nom affiché, famille)
ETFS: list[tuple[str, str, str]] = [
    ("XLE", "Energy Select Sector SPDR (pétrole et gaz US)", "energie"),
    ("ICLN", "iShares Global Clean Energy", "energie"),
    ("URA", "Global X Uranium", "energie"),
    ("IBIT", "iShares Bitcoin Trust", "bitcoin"),
    ("FBTC", "Fidelity Wise Origin Bitcoin Fund", "bitcoin"),
    ("URTH", "iShares MSCI World", "indices"),
    ("SPY", "SPDR S&P 500", "indices"),
    ("CAC.PA", "Amundi CAC 40", "indices"),
    ("EXSA.DE", "iShares STOXX Europe 600", "indices"),
]
FAMILIES = {"energie": "Énergie", "bitcoin": "Bitcoin", "indices": "Grands indices"}

# Matières premières (table commodity_prices), même API et même réglage de publication.
# GC=F : contrat à terme sur l'or du COMEX (échéance la plus proche), en dollars par once
# troy (31,1 g) : la référence de cotation la plus suivie, au plus près du cours au comptant.
GOLD = "GC=F"
COMMODITIES: list[tuple[str, str]] = [(GOLD, "Or (COMEX, contrat le plus proche)")]


def parse(payload: dict, symbol: str) -> list[dict]:
    result = payload["chart"]["result"][0]
    meta = result["meta"]
    offset = timedelta(seconds=meta.get("gmtoffset", 0))
    closes = result["indicators"]["quote"][0]["close"]
    rows = []
    for seconds, close in zip(result.get("timestamp") or [], closes, strict=True):
        if close is None:  # jour sans cotation
            continue
        # Jour de cotation dans le fuseau de la bourse, horodaté à minuit UTC.
        day = (datetime.fromtimestamp(seconds, UTC) + offset).date()
        rows.append(
            {
                "ts": datetime(day.year, day.month, day.day, tzinfo=UTC),
                "symbol": symbol,
                "close": float(close),
                "currency": meta.get("currency"),
                "source": SOURCE,
            }
        )
    return rows


def fetch(symbol: str, start: date, end: date) -> list[dict]:
    """Clôtures quotidiennes de start à end. La séance du jour n'apparaît qu'une fois close
    côté Yahoo ; avant, sa valeur provisoire est remplacée à l'ingestion suivante."""
    period1 = int(datetime(start.year, start.month, start.day, tzinfo=UTC).timestamp())
    period2 = int(datetime(end.year, end.month, end.day, tzinfo=UTC).timestamp()) + 86_400
    response = http.get(
        URL.format(symbol=symbol),
        params={"period1": period1, "period2": period2, "interval": "1d"},
        headers={"User-Agent": "Mozilla/5.0"},  # Yahoo refuse les clients sans User-Agent
        timeout=60,
        attempts=3,
    )
    response.raise_for_status()
    return parse(response.json(), symbol)
