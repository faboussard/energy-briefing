"""Prix day-ahead de l'électricité via Energy-Charts (Fraunhofer ISE).

API gratuite et sans clé : https://api.energy-charts.info
Les prix sont ceux du couplage européen day-ahead (SDAC), publiés vers 13 h pour le
lendemain. Licence CC BY 4.0 : citer la source (Bundesnetzagentur | SMARD.de via Energy-Charts).
Sert de source par défaut tant qu'aucun jeton ENTSO-E n'est configuré.
"""

from datetime import UTC, date, datetime

import httpx

URL = "https://api.energy-charts.info/price"
SOURCE = "energy-charts"
# Nom de zone de marché attendu par l'API (l'Allemagne partage sa zone avec le Luxembourg).
BIDDING_ZONES = {"FR": "FR", "DE": "DE-LU", "BE": "BE", "NL": "NL", "ES": "ES", "IT": "IT-North"}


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
    """Prix de start à end inclus (au pas publié, 15 min depuis octobre 2025)."""
    params = {"bzn": BIDDING_ZONES[zone], "start": start.isoformat(), "end": end.isoformat()}
    response = httpx.get(URL, params=params, timeout=30)
    response.raise_for_status()
    return parse(response.json(), zone)
