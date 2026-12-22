"""La série européenne garde le marché, la semaine et l'unité d'origine."""

from datetime import UTC, date, datetime, timedelta

from conftest import write
from fastapi.testclient import TestClient

from energy_briefing import facts
from energy_briefing.sources import eu_cereals
from energy_briefing.web.app import app


def test_parse_cereal_prices_keeps_only_selected_french_markets():
    base = {
        "memberStateCode": "FR",
        "beginDate": "07/12/2026",
        "referencePeriod": "17/12/2026",
        "unit": "TONNES",
        "price": "€239,65",
        "productName": "Milling wheat",
        "marketName": "Rouen",
        "stageName": "Rendu Port - Delivered",
    }
    rows = eu_cereals.parse([base, {**base, "marketName": "La Pallice"}])
    assert len(rows) == 1
    assert rows[0]["product"] == "wheat"
    assert rows[0]["market"] == "Rouen"
    assert rows[0]["ts"].date() == date(2026, 12, 7)
    assert rows[0]["price_eur_t"] == 239.65
    assert rows[0]["updated"].date() == date(2026, 12, 17)


def test_cereal_price_reaches_public_api(qdb):
    week = facts.paris_today() - timedelta(days=14)
    write(
        "cereal_prices",
        [
            {
                "ts": datetime(week.year, week.month, week.day, tzinfo=UTC),
                "product": "wheat",
                "market": "Rouen",
                "price_eur_t": 239.65,
                "updated": datetime(week.year, week.month, week.day, tzinfo=UTC),
                "source": eu_cereals.SOURCE,
            }
        ],
        ("product", "market", "source"),
    )
    response = TestClient(app).get("/api/agriculture")
    assert response.status_code == 200
    wheat = response.json()["series"]["wheat"]
    assert wheat["latest"]["price_eur_t"] == 239.65
    assert wheat["points"] == [[week.isoformat(), 239.65]]
