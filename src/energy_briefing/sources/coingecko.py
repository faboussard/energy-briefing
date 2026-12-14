"""Cours quotidien du bitcoin via CoinGecko (agrégat de centaines de plateformes).

API publique sans clé : un an d'historique au plus (365 jours), une dizaine d'appels par
minute. Une clé « Demo » gratuite (COINGECKO_API_KEY) relâche la limite de débit, pas celle
de l'historique. Conditions : mention « Data provided by CoinGecko » avec un lien vers
coingecko.com partout où les données sont affichées (voir ATTRIBUTION, reprise sur le site).

Avec interval=daily, CoinGecko renvoie un point par jour à 0 h UTC, plus un dernier point à
l'heure de l'appel : on garde une ligne par jour UTC (la dernière valeur connue du jour), la
ligne du jour en cours est donc remplacée à chaque ingestion (déduplication).
"""

from datetime import UTC, datetime

from energy_briefing.sources import http

URL = "https://api.coingecko.com/api/v3/coins/{coin}/market_chart"
SOURCE = "coingecko"
ATTRIBUTION = "Data provided by CoinGecko"
ATTRIBUTION_URL = "https://www.coingecko.com"
COINS = {"BTC": "bitcoin"}
MAX_DAYS = 365  # limite de l'API publique


def parse(payload: dict, asset: str, currency: str) -> list[dict]:
    if "prices" not in payload:
        raise RuntimeError(f"CoinGecko : réponse inattendue ({str(payload)[:200]})")
    caps = {ms: v for ms, v in payload.get("market_caps", [])}
    volumes = {ms: v for ms, v in payload.get("total_volumes", [])}
    by_day: dict = {}
    for ms, price in payload["prices"]:  # ordre chronologique : le dernier point du jour gagne
        if price is None:
            continue
        moment = datetime.fromtimestamp(ms / 1000, UTC)
        by_day[moment.date()] = {
            "ts": datetime(moment.year, moment.month, moment.day, tzinfo=UTC),
            "asset": asset,
            "currency": currency,
            "price": float(price),
            "market_cap": caps.get(ms),
            "volume": volumes.get(ms),
            "source": SOURCE,
        }
    return [by_day[d] for d in sorted(by_day)]


def fetch(days: int, currency: str = "EUR", asset: str = "BTC", api_key: str = "") -> list[dict]:
    """Les `days` derniers jours (365 au plus), dans la devise demandée (EUR ou USD)."""
    headers = {"x-cg-demo-api-key": api_key} if api_key else None
    response = http.get(
        URL.format(coin=COINS[asset]),
        params={
            "vs_currency": currency.lower(),
            "days": max(1, min(days, MAX_DAYS)),
            "interval": "daily",
        },
        headers=headers,
        timeout=60,
        attempts=3,
        base_delay=10,  # 429 fréquents sans clé : on laisse le temps au compteur de redescendre
    )
    response.raise_for_status()
    return parse(response.json(), asset, currency)
