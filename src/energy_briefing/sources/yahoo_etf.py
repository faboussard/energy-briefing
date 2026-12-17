"""Cours de clôture des ETF suivis, via Yahoo Finance (même API que yahoo_ttf.py).

Donnée indicative. Les conditions de Yahoo interdisent la redistribution : comme pour le TTF,
le téléchargement et la publication dépendent d'un réglage (PUBLISH_ETF), coupé par défaut.
Stooq, piste gratuite étudiée, protège désormais ses fichiers par un test anti-robot.

Les ETF les plus suivis, ceux des grands indices actions, en trois familles :
- monde : MSCI World (en dollars à New York, en euros à Paris) et pays émergents ;
- États-Unis : S&P 500 et Nasdaq-100 ;
- Europe : STOXX Europe 600, CAC 40 et DAX.
Le bitcoin et l'or ont leur propre rubrique : pas d'ETF bitcoin ni d'ETF sectoriel ici.
"""

from datetime import UTC, date, datetime, timedelta

from energy_briefing.sources import http
from energy_briefing.sources.yahoo_ttf import URL

SOURCE = "yahoo (indicatif)"

# (symbole Yahoo, nom affiché, famille)
ETFS: list[tuple[str, str, str]] = [
    ("URTH", "iShares MSCI World", "monde"),
    ("CW8.PA", "Amundi MSCI World (Paris)", "monde"),
    ("EEM", "iShares MSCI Emerging Markets", "monde"),
    ("SPY", "SPDR S&P 500", "usa"),
    ("QQQ", "Invesco QQQ (Nasdaq-100)", "usa"),
    ("EXSA.DE", "iShares STOXX Europe 600", "europe"),
    ("CAC.PA", "Amundi CAC 40", "europe"),
    ("EXS1.DE", "iShares Core DAX", "europe"),
]
FAMILIES = {"monde": "Monde", "usa": "États-Unis", "europe": "Europe"}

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
