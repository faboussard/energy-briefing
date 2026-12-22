"""La série européenne garde le marché, la semaine et l'unité d'origine."""

from datetime import UTC, date, datetime, timedelta

from conftest import write
from fastapi.testclient import TestClient

from energy_briefing import briefing, facts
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
    previous = week - timedelta(days=7)
    write(
        "cereal_prices",
        [
            {
                "ts": datetime(previous.year, previous.month, previous.day, tzinfo=UTC),
                "product": "wheat",
                "market": "Rouen",
                "price_eur_t": 200.0,
                "updated": datetime(previous.year, previous.month, previous.day, tzinfo=UTC),
                "source": eu_cereals.SOURCE,
            },
            {
                "ts": datetime(week.year, week.month, week.day, tzinfo=UTC),
                "product": "wheat",
                "market": "Rouen",
                "price_eur_t": 239.65,
                "updated": datetime(week.year, week.month, week.day, tzinfo=UTC),
                "source": eu_cereals.SOURCE,
            },
        ],
        ("product", "market", "source"),
    )
    response = TestClient(app).get("/api/agriculture")
    assert response.status_code == 200
    wheat = response.json()["series"]["wheat"]
    assert wheat["latest"]["price_eur_t"] == 239.65
    assert wheat["points"] == [[previous.isoformat(), 200.0], [week.isoformat(), 239.65]]
    assert wheat["observations"] == 2
    compact = facts.cereal_brief_facts()
    assert compact["products"][0]["previous_week"] == previous.isoformat()
    assert compact["products"][0]["change_since_previous_pct"] == 19.8
    prompt = briefing.build_prompt(
        {"date": week.isoformat(), "storage": [], "agriculture": compact}
    )
    assert "hausse de 19,8 %" in prompt


def test_qwen_prompt_includes_dated_agriculture_section():
    prompt = briefing.system_prompt(agriculture=True)
    assert "### Agriculture" in prompt
    assert "physiques hebdomadaires" in prompt
    assert "pas forcément en sept jours" in prompt
    assert "### Agriculture" not in briefing.system_prompt()


def test_agriculture_section_and_news_are_replaced_with_verified_facts():
    facts_block = {
        "products": [
            {
                "name": "Blé meunier · Rouen",
                "week": "2026-12-07",
                "price_eur_t": 239.65,
                "previous_week": "2026-11-30",
                "change_since_previous_pct": -0.5,
            }
        ]
    }
    generated = (
        "- **Agriculture** : prix aujourd'hui.\n\n### Gaz\n\nTexte.\n\n"
        "### Agriculture\n\nCause inventée.\n\n### Bitcoin\n\nTexte.\n\n"
        "---\n**Actualités**\nSans lien."
    )
    result = briefing.finalize_sections(generated, facts_block)
    assert "Blé meunier · Rouen : 239,65 €/tonne, semaine du 07/12/2026" in result
    assert "baisse de 0,5 % depuis le relevé du 30/11/2026" in result
    assert result.index("### Agriculture") < result.index("### Bitcoin")
    assert "Cause inventée" not in result and "Sans lien" not in result
    assert "**Agriculture** : Blé meunier · Rouen à 239,65" in result
