"""Prix day-ahead de l'électricité via la Transparency Platform d'ENTSO-E.

ENTSO-E (les gestionnaires de réseau européens, dont RTE) doit publier ces prix
(règlement UE 543/2013). API gratuite, mais il faut un jeton :
compte sur transparency.entsoe.eu, puis mail à transparency@entsoe.eu
(objet « Restful API access »). Le jeton se met dans ENTSOE_TOKEN.

La réponse est un document XML (Publication_MarketDocument) :
TimeSeries > Period (timeInterval, resolution) > Point (position, price.amount).
Piège : en courbe A03, un Point absent veut dire « même prix que le précédent ».
"""

import re
import xml.etree.ElementTree as ET
from datetime import UTC, date, datetime, timedelta

from energy_briefing.sources import http

URL = "https://web-api.tp.entsoe.eu/api"
SOURCE = "entsoe"
# Codes EIC des zones de marché.
DOMAINS = {
    "FR": "10YFR-RTE------C",
    "DE": "10Y1001A1001A82H",  # DE-LU
    "BE": "10YBE----------2",
    "NL": "10YNL----------L",
    "ES": "10YES-REE------0",
}


def _local(tag: str) -> str:
    """'{namespace}price.amount' -> 'price.amount' : le namespace change selon la version."""
    return tag.rsplit("}", 1)[-1]


def _child(element: ET.Element, name: str) -> ET.Element | None:
    return next((c for c in element if _local(c.tag) == name), None)


def _resolution(text: str) -> timedelta:
    match = re.fullmatch(r"PT(\d+)M", text)
    if not match:
        raise ValueError(f"Résolution inattendue : {text}")
    return timedelta(minutes=int(match.group(1)))


def parse(xml: str | bytes, zone: str) -> list[dict]:
    root = ET.fromstring(xml)
    if _local(root.tag) == "Acknowledgement_MarketDocument":
        reason = " ".join(e.text or "" for e in root.iter() if _local(e.tag) == "text")
        raise RuntimeError(f"ENTSO-E a refusé la requête : {reason.strip()}")

    prices: dict[datetime, float] = {}
    for period in (e for e in root.iter() if _local(e.tag) == "Period"):
        interval = _child(period, "timeInterval")
        start = datetime.fromisoformat(_child(interval, "start").text.replace("Z", "+00:00"))
        end = datetime.fromisoformat(_child(interval, "end").text.replace("Z", "+00:00"))
        step = _resolution(_child(period, "resolution").text)

        by_position = {
            int(_child(p, "position").text): float(_child(p, "price.amount").text)
            for p in period
            if _local(p.tag) == "Point"
        }
        n_slots = int((end - start) / step)
        last = None
        for position in range(1, n_slots + 1):
            last = by_position.get(position, last)  # A03 : on répète le dernier prix connu
            if last is not None:
                prices[start + (position - 1) * step] = last

    return [
        {"ts": ts, "zone": zone, "price_eur_mwh": price, "source": SOURCE}
        for ts, price in sorted(prices.items())
    ]


def fetch(zone: str, start: date, end: date, token: str) -> list[dict]:
    """Prix de start à end inclus."""
    begin = datetime(start.year, start.month, start.day, tzinfo=UTC) - timedelta(hours=1)
    stop = datetime(end.year, end.month, end.day, tzinfo=UTC) + timedelta(hours=23)
    params = {
        "securityToken": token,
        "documentType": "A44",  # prix
        "contract_MarketAgreement.type": "A01",  # day-ahead
        "in_Domain": DOMAINS[zone],
        "out_Domain": DOMAINS[zone],
        "periodStart": begin.strftime("%Y%m%d%H%M"),
        "periodEnd": stop.strftime("%Y%m%d%H%M"),
    }
    response = http.get(URL, params=params, timeout=60)
    # Les erreurs métier (jeton invalide, pas de données) arrivent en XML avec un code 4xx.
    if response.status_code >= 400 and b"Acknowledgement" not in response.content:
        response.raise_for_status()
    return parse(response.content, zone)
