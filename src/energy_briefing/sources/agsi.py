"""Stockages de gaz via AGSI+ (Gas Infrastructure Europe).

Taux de remplissage quotidien des stockages, par pays et pour l'UE. Gratuit avec une clé :
compte sur https://agsi.gie.eu, clé à mettre dans AGSI_API_KEY.
Le stockage est un moteur clé du prix du gaz en hiver : un stock bas fait craindre
une pénurie en fin d'hiver et soutient les prix.

Unités de l'API : gasInStorage en TWh, injection/withdrawal en GWh/jour,
full et trend en % (trend = variation du taux de remplissage sur la journée).
"""

from datetime import UTC, date, datetime

import httpx

URL = "https://agsi.gie.eu/api"
SOURCE = "agsi"


def _number(value) -> float | None:
    if value in (None, "", "-"):
        return None
    return float(value)


def parse(payload: dict, country: str) -> list[dict]:
    if payload.get("error"):
        raise RuntimeError(f"AGSI+ : {payload.get('message') or payload['error']}")
    rows = []
    for item in payload.get("data", []):
        day = date.fromisoformat(item["gasDayStart"])
        rows.append(
            {
                "ts": datetime(day.year, day.month, day.day, tzinfo=UTC),
                "country": country,
                "full_pct": _number(item.get("full")),
                "gas_twh": _number(item.get("gasInStorage")),
                "injection_gwh": _number(item.get("injection")),
                "withdrawal_gwh": _number(item.get("withdrawal")),
                "trend_pct": _number(item.get("trend")),
                "source": SOURCE,
            }
        )
    return rows


def fetch(country: str, start: date, end: date, api_key: str) -> list[dict]:
    """country : code pays (FR, DE...) ou EU pour l'agrégat européen."""
    params = {"from": start.isoformat(), "to": end.isoformat(), "size": 300}
    if country == "EU":
        params["type"] = "eu"
    else:
        params["country"] = country
    # L'API est parfois lente (l'Allemagne compte des dizaines de sites) : 2 essais.
    for attempt in range(2):
        try:
            response = httpx.get(URL, params=params, headers={"x-key": api_key}, timeout=90)
            break
        except httpx.TimeoutException:
            if attempt == 1:
                raise
    response.raise_for_status()
    return parse(response.json(), country)
