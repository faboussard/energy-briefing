"""Faits transmis au modèle, routes du site et outils MCP, sur un QuestDB jetable.

Les données sont fabriquées pour que chaque résultat attendu se calcule de tête.
"""

from datetime import UTC, date, datetime, timedelta

import pytest
from conftest import paris_midnight, price_rows, write
from fastapi.testclient import TestClient
from mcp.server.mcpserver.exceptions import ToolError

from energy_briefing import briefing, facts, mcp_server
from energy_briefing.web.app import app

SYMBOLS = ("zone", "source")

# --- Journées de Paris, changements d'heure, quarts d'heure -------------------------------


def test_daily_power_on_the_spring_dst_day(qdb):
    """30/03/2025 : 23 heures à Paris. 2 h de prix négatifs, le reste à 50 €/MWh."""
    day = date(2025, 3, 30)
    prices = [-10.0, -10.0] + [50.0] * 21
    write("power_prices", price_rows("FR", paris_midnight(day), prices), SYMBOLS)
    # Bruit autour de la journée : 23 h la veille et 0 h le lendemain (heure de Paris).
    write(
        "power_prices", price_rows("FR", paris_midnight(day) - timedelta(hours=1), [999.0]), SYMBOLS
    )
    write(
        "power_prices", price_rows("FR", paris_midnight(day + timedelta(days=1)), [999.0]), SYMBOLS
    )

    [result] = facts.daily_power_range("FR", day, day)
    assert result["day"] == "2025-03-30"
    assert result["negative_hours"] == 2.0
    assert result["min"] == -10.0 and result["max"] == 50.0
    assert result["avg"] == round((2 * -10 + 21 * 50) / 23, 1)


def test_daily_power_with_quarter_hours(qdb):
    """05/10/2025, au quart d'heure : 6 quarts d'heure négatifs = 1,5 h."""
    day = date(2025, 10, 5)
    prices = [-1.0] * 6 + [80.0] * 90
    write("power_prices", price_rows("FR", paris_midnight(day), prices, step_minutes=15), SYMBOLS)

    [result] = facts.daily_power_range("FR", day, day)
    assert result["negative_hours"] == 1.5
    assert result["avg"] == round((6 * -1 + 90 * 80) / 96, 1)


def test_summary_lists_missing_days(qdb):
    for offset, price in [(0, 40.0), (2, 60.0)]:  # le 2 est absent
        d = date(2026, 11, 1) + timedelta(days=offset)
        write("power_prices", price_rows("FR", paris_midnight(d), [price] * 24), SYMBOLS)

    days = facts.daily_power_range("FR", date(2026, 11, 1), date(2026, 11, 3))
    summary = facts.summarize_days(days, date(2026, 11, 1), date(2026, 11, 3))
    assert summary["missing_days"] == ["2026-11-02"]
    assert summary["period_avg"] == 50.0
    assert summary["highest_day"] == {"day": "2026-11-03", "avg": 60.0}


def fill_days(zone: str, today: date, daily_avg: dict[int, float]) -> None:
    """daily_avg : {décalage en jours par rapport à today : prix constant de la journée}."""
    for offset, price in daily_avg.items():
        d = today + timedelta(days=offset)
        write("power_prices", price_rows(zone, paris_midnight(d), [price] * 24), SYMBOLS)


def test_power_facts_changes_are_precomputed(qdb, monkeypatch):
    today = date(2026, 12, 8)
    monkeypatch.setattr(facts, "paris_today", lambda: today)
    fill_days("FR", today, {-7: 80.0, -6: 80.0, -5: 80.0, -4: 80.0, -3: 80.0, -2: 80.0})
    fill_days("FR", today, {-1: 100.0, 0: 90.0, 1: 45.0})

    result = facts.power_facts("FR", today)
    assert result["today"]["avg"] == 90.0
    assert result["yesterday_avg"] == 100.0
    assert result["change_vs_yesterday_pct"] == -10.0
    assert result["avg_7_days_before"] == round((6 * 80 + 100) / 7, 1)
    assert result["tomorrow"]["avg"] == 45.0
    assert result["tomorrow_vs_today_pct"] == -50.0


def test_unpublished_ttf_never_reaches_the_model(qdb):
    ts = datetime(2026, 12, 7, tzinfo=UTC)
    row = {"ts": ts, "contract": "TTF front-month", "close": 31.4, "source": "yahoo (indicatif)"}
    write("gas_prices", [row], ("contract", "source"))

    snapshot = facts.snapshot(date(2026, 12, 8))
    assert snapshot["gas"] == {}
    prompt = briefing.generate(date(2026, 12, 8), dry_run=True)["content"]
    assert "31.4" not in prompt and "yahoo" not in prompt.lower()


def test_published_ttf_is_in_the_facts(qdb, override):
    override(publish_ttf=True)
    rows = [
        {"ts": datetime(2026, 12, d, tzinfo=UTC), "contract": "TTF front-month", "close": c}
        for d, c in [(4, 30.0), (7, 33.0)]
    ]
    write("gas_prices", rows, ("contract",))
    gas = facts.snapshot(date(2026, 12, 8))["gas"]
    assert (gas["last_close"], gas["change_vs_previous_pct"]) == (33.0, 10.0)


# --- Routes du site (sans démarrer l'assistant : TestClient hors bloc with) -----------------


@pytest.fixture
def client(qdb):
    return TestClient(app)


def test_api_config_hides_unpublished_ttf(client):
    config = client.get("/api/config").json()
    assert config["publish_ttf"] is False
    assert "ttf" not in config["compare_metrics"]


def test_api_gas_and_compare_refuse_unpublished_ttf(client):
    write(
        "gas_prices",
        [{"ts": datetime.now(UTC), "contract": "TTF front-month", "close": 31.4}],
        ("contract",),
    )
    assert client.get("/api/gas").json() == []
    assert client.get("/api/compare", params={"metric": "ttf"}).status_code == 404


def test_api_power_daily(client):
    today = facts.paris_today()
    fill_days("FR", today, {-2: 40.0, -1: 50.0})
    data = client.get("/api/power/daily", params={"days": 7}).json()
    assert set(data) == {"FR", "DE"}
    assert [d["avg"] for d in data["FR"]] == [40.0, 50.0]
    assert data["DE"] == []


def test_api_rejects_out_of_range_parameters(client):
    assert client.get("/api/power/daily", params={"days": 5000}).status_code == 422
    assert client.get("/api/compare", params={"metric": "oil"}).status_code == 422


def test_api_snapshot_and_empty_briefing(client):
    assert client.get("/api/briefing").json() is None
    snapshot = client.get("/api/snapshot").json()
    assert {"date", "power", "gas", "storage"} <= set(snapshot)
    assert "news" not in snapshot


def test_api_briefing_is_rendered_without_raw_html(client):
    day = date(2026, 12, 8)
    write(
        "briefings",
        [
            {
                "ts": datetime(2026, 12, 8, tzinfo=UTC),
                "model": "test",
                "created_at": datetime(2026, 12, 8, 6, tzinfo=UTC),
                "content": "## Titre\n<script>alert(1)</script>",
            }
        ],
        ("model",),
    )
    result = client.get("/api/briefing", params={"day": day.isoformat()}).json()
    assert "<h2>Titre</h2>" in result["html"]
    assert "<script>" not in result["html"]


def test_api_chat_validates_size_before_calling_the_model(client):
    too_long = [{"role": "user", "content": "x" * 4001}]
    assert client.post("/api/chat", json={"messages": too_long}).status_code == 422
    too_many = [{"role": "user", "content": "?"}] * 21
    assert client.post("/api/chat", json={"messages": too_many}).status_code == 422
    assert client.post("/api/chat", json={"messages": []}).status_code == 422


# --- Outils MCP ---------------------------------------------------------------------------


def test_mcp_power_history_summary(qdb):
    fill_days("FR", date(2026, 11, 1), {0: 40.0, 1: 60.0})
    result = mcp_server.power_history("fr", start="2026-11-01", end="2026-11-02")
    assert result["summary"]["period_avg"] == 50.0
    with pytest.raises(ToolError, match="trop longue"):
        mcp_server.power_history("FR", start="2024-01-01", end="2026-01-01")


@pytest.mark.parametrize(
    ("sql", "message"),
    [
        ("SELECT * FROM gas_prices", "TTF"),
        ("SELECT 1; DROP TABLE power_prices", "Une seule requête"),
        (
            "DROP TABLE power_prices",
            "permission denied",
        ),  # refusé par QuestDB (utilisateur en lecture seule)
        ("SELECT * FROM table_inexistante", "does not exist"),
    ],
)
def test_mcp_run_query_refusals(qdb, sql, message):
    with pytest.raises(ToolError, match=message):
        mcp_server.run_query(sql)
    assert "power_prices" in mcp_server.list_tables()["tables"]


def test_mcp_run_query_truncates(qdb):
    result = mcp_server.run_query("SELECT x FROM long_sequence(500)")
    assert (result["row_count"], result["truncated"]) == (mcp_server.MAX_ROWS, True)


def test_mcp_snapshot_reads_tomorrow_even_if_asked_for_tomorrow(qdb, monkeypatch):
    """Régression : day=demain faisait de demain le « today » de l'outil, et « tomorrow: null »
    était lu par le modèle comme « prix de demain non publiés »."""
    today = date(2026, 12, 8)
    monkeypatch.setattr(facts, "paris_today", lambda: today)
    fill_days("FR", today, {0: 280.0, 1: 214.0})

    for day in (None, "2026-12-09"):
        fr = mcp_server.market_snapshot(day)["power"][0]
        assert (fr["today"]["day"], fr["tomorrow"]["day"]) == ("2026-12-08", "2026-12-09")
        assert fr["tomorrow"]["avg"] == 214.0
    # Une absence est expliquée en toutes lettres, pas par null.
    de = mcp_server.market_snapshot()["power"][1]
    assert "aucun prix trouvé" in de["tomorrow"]


def test_api_intraday_on_an_empty_database(client):
    """Régression : max(ts) ne renvoie aucune ligne sur une table vide dans QuestDB."""
    assert client.get("/api/power/intraday").json() == {"day": None, "series": {}}


def test_history_monthly_power_uses_paris_months(client):
    # 31/01/2026 à 23 h 30 UTC = 1er février 0 h 30 à Paris : compte pour février.
    write(
        "power_prices", price_rows("FR", datetime(2026, 1, 15, tzinfo=UTC), [10.0, 30.0]), SYMBOLS
    )
    write(
        "power_prices",
        price_rows("FR", datetime(2026, 1, 31, 23, 30, tzinfo=UTC), [100.0]),
        SYMBOLS,
    )
    write("power_prices", price_rows("DE", datetime(2026, 1, 15, tzinfo=UTC), [999.0]), SYMBOLS)

    history = client.get("/api/history").json()
    assert history["power"] == {"FR": [["2026-01-01", 20.0], ["2026-02-01", 100.0]]}
    assert set(history["storage"]) == {"FR", "EU"}


def test_api_top_stories_counts_distinct_media(client):
    now = datetime.now(UTC).replace(microsecond=0)
    titles = [
        ("Le Monde", "Emmanuel Macron annonce huit réacteurs EPR2 supplémentaires", 1),
        ("Le Figaro", "Nucléaire : Macron officialise huit nouveaux réacteurs EPR2", 2),
        ("Le Figaro", "Nucléaire : Macron officialise huit nouveaux réacteurs EPR2", 3),  # doublon
        ("LNG Prime", "Qatar ships first LNG cargo", 4),
        ("Le Parisien", "Macron : huit réacteurs EPR2 de plus", 24 * 10),  # hors des 7 jours
    ]
    write(
        "news",
        [
            {
                "ts": now - timedelta(hours=h),
                "source": source,
                "lang": "fr",
                "title": title,
                "link": f"https://example.org/{h}",
                "summary": None,
            }
            for source, title, h in titles
        ],
        ("source", "lang"),
    )
    [story] = client.get("/api/top-stories").json()
    assert story["media_count"] == 2 and story["sources"] == ["Le Figaro", "Le Monde"]
    assert len(story["articles"]) == 2
    assert "top_stories" not in client.get("/api/snapshot").json()
    # Le point du jour reçoit les sujets, sans le détail des articles.
    [compact] = facts.snapshot()["top_stories"]
    assert compact["media_count"] == 2 and "articles" not in compact
    # Rubrique Actualités : le même sujet, rangé dans son thème, avec ses médias.
    groups = client.get("/api/news/themes?days=3").json()
    # Rubrique Énergie : les deux plus grands sujets (EPR2 repris par 2 médias, puis le GNL).
    assert [g["key"] for g in groups] == ["energie"]
    assert [s["media_count"] for s in groups[0]["stories"]] == [2, 1]


def write_gas_months(prices: dict[tuple[int, int], float]):
    write(
        "gas_prices_monthly",
        [
            {
                "ts": datetime(y, m, 1, tzinfo=UTC),
                "hub": "TTF",
                "price": p,
                "updated": datetime(2026, 11, 24, tzinfo=UTC),
                "source": "insee",
            }
            for (y, m), p in prices.items()
        ],
        ("hub", "source"),
    )


def test_gas_monthly_facts_and_history(client):
    write_gas_months({(2025, 10): 32.0, (2026, 9): 80.0, (2026, 10): 100.0})
    gas = facts.gas_monthly_facts()
    assert gas["month"] == "octobre 2026" and gas["avg_eur_mwh"] == 100.0
    assert gas["previous_month"] == "septembre 2026"
    assert gas["change_vs_previous_month_pct"] == 25.0
    assert gas["change_vs_1_year_pct"] == 212.5
    assert gas["source_updated"] == "2026-11-24"

    history = client.get("/api/history").json()
    assert history["gas"]["TTF"][-1] == ["2026-10-01", 100.0]
    assert history["gas_updated"] == "2026-11-24"
    assert client.get("/api/snapshot").json()["gas_monthly"]["avg_eur_mwh"] == 100.0

    tool = mcp_server.gas_monthly_prices(months=2)
    assert [m["month"] for m in tool["monthly"]] == ["septembre 2026", "octobre 2026"]
    # Le TTF quotidien (Yahoo) reste caché, pas la moyenne mensuelle de l'Insee.
    assert mcp_server.run_query("SELECT price FROM gas_prices_monthly")["row_count"] == 3


def test_gas_tool_says_when_nothing_is_loaded(qdb):
    with pytest.raises(ToolError, match="Je ne trouve pas"):
        mcp_server.gas_monthly_prices()
    assert facts.gas_monthly_facts() == {}


def test_site_news_feed_shows_specialized_media_only(client):
    now = datetime.now(UTC).replace(microsecond=0)
    write(
        "news",
        [
            {
                "ts": now - timedelta(hours=i + 1),
                "source": source,
                "lang": "fr",
                "title": f"Titre {i}",
                "link": f"https://example.org/{i}",
                "summary": None,
            }
            for i, source in enumerate(["L'EnerGeek", "BFM"])
        ],
        ("source", "lang"),
    )
    assert [a["source"] for a in client.get("/api/news").json()] == ["L'EnerGeek"]
    # L'assistant cherche dans tous les médias.
    assert len(mcp_server.search_news()["articles"]) == 2
