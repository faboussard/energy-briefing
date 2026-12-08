"""Prix day-ahead de l'électricité via Energy-Charts (Fraunhofer ISE).

API gratuite et sans clé : https://api.energy-charts.info
Les prix sont ceux du couplage européen day-ahead (SDAC), publiés vers 13 h pour le
lendemain. Licence CC BY 4.0 : citer la source (Bundesnetzagentur | SMARD.de via Energy-Charts).
Sert de source par défaut tant qu'aucun jeton ENTSO-E n'est configuré.
"""

import time
from datetime import UTC, date, datetime

import httpx

URL = "https://api.energy-charts.info/price"
SOURCE = "energy-charts"
# Nom de zone de marché attendu par l'API (l'Allemagne partage sa zone avec le Luxembourg).
BIDDING_ZONES = {"FR": "FR", "DE": "DE-LU", "BE": "BE", "NL": "NL", "ES": "ES", "IT": "IT-North"}
# Jusqu'au 30 septembre 2018, l'Autriche faisait partie de la zone allemande.
DE_AT_LU_UNTIL = date(2018, 9, 30)


def bidding_zone(zone: str, day: date) -> str:
    if zone == "DE" and day <= DE_AT_LU_UNTIL:
        return "DE-AT-LU"
    return BIDDING_ZONES[zone]


def parse(payload: dict, zone: str) -> list[dict]:
    rows = []
    for seconds, price in zip(payload["unix_seconds"], payload["price"], strict=True):
        if price is None:
            continue
        rows.append(
            {
                "ts": datetime.fromtimestamp(seconds, UTC),
                "zone": zone,
                "price_eur_mwh": float(price),
                "source": SOURCE,
            }
        )
    return rows


def fetch(zone: str, start: date, end: date) -> list[dict]:
    """Prix de start à end inclus (horaires jusqu'en septembre 2025, puis au quart d'heure).

    start et end doivent être dans la même zone de marché (voir bidding_zone).
    L'API limite le débit (erreur 429) : on attend de plus en plus longtemps avant de réessayer.
    """
    params = {"bzn": bidding_zone(zone, start), "start": start.isoformat(), "end": end.isoformat()}
    for wait in (0, 5, 15, 30, 60):
        time.sleep(wait)
        response = httpx.get(URL, params=params, timeout=60)
        if response.status_code == 429:
            continue
        if response.status_code == 404:  # « No content available » : journée absente de la source
            return []
        response.raise_for_status()
        return parse(response.json(), zone)
    response.raise_for_status()
    return []
