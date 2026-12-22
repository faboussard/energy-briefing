"""Prix hebdomadaires des céréales françaises, Commission européenne (€/tonne).

Ces prix physiques par marché ne sont pas des contrats à terme Euronext. La source
est publique et la réutilisation des contenus de la Commission est CC BY 4.0,
sous réserve d'éventuelles mentions spécifiques au jeu de données.
"""

from datetime import UTC, date, datetime

from energy_briefing.sources import http

SOURCE = "commission-europeenne"
URL = "https://api.tech.ec.europa.eu/agrifood/api/cereal/prices"
ATTRIBUTION = "Commission européenne, Agri-food Data Portal (CC BY 4.0)"
# Même stade de vente pour rendre la présentation des trois séries cohérente.
SERIES = {
    ("Milling wheat", "Rouen", "Rendu Port - Delivered"): ("wheat", "Blé meunier · Rouen"),
    ("Feed maize", "Bordeaux", "Rendu Port - Delivered"): ("maize", "Maïs fourrager · Bordeaux"),
    ("Feed barley", "Rouen", "Rendu Port - Delivered"): ("barley", "Orge fourragère · Rouen"),
}


def parse(payload: list[dict]) -> list[dict]:
    rows = []
    for item in payload:
        series = SERIES.get(
            (item.get("productName"), item.get("marketName"), item.get("stageName"))
        )
        if not series or item.get("memberStateCode") != "FR" or item.get("unit") != "TONNES":
            continue
        raw = item.get("price", "")
        if not raw:
            continue
        value = float(raw.replace("€", "").replace("\u202f", "").replace(" ", "").replace(",", "."))
        if value <= 0:
            continue
        rows.append(
            {
                "ts": datetime.strptime(item["beginDate"], "%d/%m/%Y").replace(tzinfo=UTC),
                "product": series[0],
                "market": item["marketName"],
                "price_eur_t": value,
                "updated": datetime.strptime(item["referencePeriod"], "%d/%m/%Y").replace(
                    tzinfo=UTC
                ),
                "source": SOURCE,
            }
        )
    return sorted(rows, key=lambda row: (row["ts"], row["product"]))


def fetch(first: date, last: date) -> list[dict]:
    response = http.get(
        URL,
        params={
            "MemberStateCodes": "FR",
            "BeginDate": first.strftime("%d/%m/%Y"),
            "EndDate": last.strftime("%d/%m/%Y"),
        },
    )
    response.raise_for_status()
    return parse(response.json())
