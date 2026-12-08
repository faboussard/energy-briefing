"""Prix du gaz TTF via Yahoo Finance : source NON officielle, données indicatives.

Le symbole TTF=F est le contrat « Dutch TTF Natural Gas » coté au NYMEX (CME), réglé
financièrement sur le TTF. La référence du marché reste ICE Endex, dont les données sont
payantes. Les conditions d'utilisation de Yahoo interdisent la redistribution :
à garder pour un usage personnel ou une démo, avec la mention « indicatif ».
"""

from datetime import UTC, date, datetime, timedelta

from energy_briefing.sources import http

URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
SOURCE = "yahoo (indicatif)"
CONTRACT = "TTF front-month"


def parse(payload: dict) -> list[dict]:
    result = payload["chart"]["result"][0]
    offset = timedelta(seconds=result["meta"].get("gmtoffset", 0))
    quote = result["indicators"]["quote"][0]
    rows = []
    for i, seconds in enumerate(result.get("timestamp") or []):
        if quote["close"][i] is None:  # jour sans cotation (week-end, séance en cours)
            continue
        # Horodatage = minuit UTC du jour de cotation, dans le fuseau de la bourse.
        day = (datetime.fromtimestamp(seconds, UTC) + offset).date()
        rows.append(
            {
                "ts": datetime(day.year, day.month, day.day, tzinfo=UTC),
                "contract": CONTRACT,
                "open": quote["open"][i],
                "high": quote["high"][i],
                "low": quote["low"][i],
                "close": quote["close"][i],
                "source": SOURCE,
            }
        )
    return rows


def fetch(start: date, end: date, symbol: str = "TTF=F") -> list[dict]:
    """Clôtures quotidiennes de start à end (historique disponible depuis octobre 2017).

    On passe des dates explicites (period1/period2) : avec range=max, Yahoo renvoie un
    historique incomplet.
    """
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
    return parse(response.json())
