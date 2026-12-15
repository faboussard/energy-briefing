"""Tests des parseurs, sur des réponses enregistrées dans tests/fixtures.

Aucun appel réseau, aucune base : uv run pytest
"""

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from energy_briefing.sources import agsi, energy_charts, entsoe, news, yahoo_ttf

FIXTURES = Path(__file__).parent / "fixtures"


def load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


def test_energy_charts_quarter_hours():
    rows = energy_charts.parse(load("energy_charts_fr.json"), "FR")
    assert len(rows) == 96  # une journée au pas de 15 min
    assert rows[0]["ts"].tzinfo is UTC
    assert rows[1]["ts"] - rows[0]["ts"] == (rows[2]["ts"] - rows[1]["ts"])
    assert {r["zone"] for r in rows} == {"FR"}


def test_entsoe_a03_repeats_missing_positions():
    rows = entsoe.parse((FIXTURES / "entsoe_fr.xml").read_bytes(), "FR")
    # 1 h au pas de 15 min = 4 créneaux ; positions 2 et 4 absentes -> prix précédent répété
    assert [r["price_eur_mwh"] for r in rows] == [100.5, 100.5, -2.0, -2.0]
    assert rows[0]["ts"] == datetime(2026, 12, 7, 23, 0, tzinfo=UTC)
    assert rows[-1]["ts"] == datetime(2026, 12, 7, 23, 45, tzinfo=UTC)


def test_entsoe_acknowledgement_is_an_error():
    with pytest.raises(RuntimeError, match="No matching data"):
        entsoe.parse((FIXTURES / "entsoe_error.xml").read_bytes(), "FR")


def test_yahoo_skips_days_without_close():
    payload = load("yahoo_ttf.json")
    rows = yahoo_ttf.parse(payload)
    closes = payload["chart"]["result"][0]["indicators"]["quote"][0]["close"]
    assert len(rows) == sum(c is not None for c in closes)
    # horodatage = minuit UTC du jour de cotation
    assert all(r["ts"].hour == 0 and r["ts"].tzinfo is UTC for r in rows)


def test_agsi_converts_strings_to_numbers():
    rows = agsi.parse(load("agsi_fr.json"), "FR")
    assert rows, "la réponse enregistrée contient des journées gazières"
    assert all(isinstance(r["full_pct"], float) and 0 <= r["full_pct"] <= 100 for r in rows)
    assert all(r["country"] == "FR" for r in rows)


def test_agsi_error_payload():
    with pytest.raises(RuntimeError, match="API key"):
        agsi.parse({"error": "access denied", "message": "Invalid or missing API key"}, "FR")


def test_agsi_key_never_in_error_message_nor_sent_on_redirect(monkeypatch):
    key = "SECRET-AGSI-KEY"
    seen = {}

    def fake_get(url, *, headers, client, **kwargs):
        seen["follow_redirects"] = client.follow_redirects
        request = httpx.Request("GET", f"{url}?x-key={headers['x-key']}")
        raise httpx.ConnectError(f"échec vers {request.url}", request=request)

    monkeypatch.setattr(agsi.http, "get", fake_get)
    with pytest.raises(RuntimeError) as error:
        agsi.fetch("FR", datetime(2026, 12, 1).date(), datetime(2026, 12, 8).date(), key)
    assert key not in str(error.value) and "***" in str(error.value)
    assert error.value.__cause__ is None and error.value.__suppress_context__
    assert seen["follow_redirects"] is False


def test_rss_skipped_feeds_are_not_requested(monkeypatch):
    requested = []

    def fake_get(url, *, headers, **kwargs):
        requested.append(url)
        assert headers["User-Agent"].startswith("PointMarche")
        return httpx.Response(200, content=b"<rss></rss>", request=httpx.Request("GET", url))

    monkeypatch.setattr(news.http, "get", fake_get)
    rows, errors = news.fetch(skip=("Energy Monitor", "Libération"))
    assert rows == [] and errors == []
    assert len(requested) == len(news.FEEDS) - 2
    assert not any("energymonitor" in u or "liberation" in u for u in requested)


def test_rss_titles_are_plain_text():
    rows = news.parse((FIXTURES / "rss_cde.xml").read_bytes(), "Connaissance des Énergies", "fr")
    assert rows
    assert all("<" not in r["title"] and r["link"].startswith("http") for r in rows)
    assert all(len(r["summary"]) <= news.MAX_SUMMARY for r in rows)


def test_backfill_chunks_split_on_german_zone_change():
    from datetime import date

    from energy_briefing.ingest import _years

    chunks = list(_years(date(2017, 6, 1), date(2019, 2, 1)))
    assert chunks == [
        (date(2017, 6, 1), date(2017, 12, 31)),
        (date(2018, 1, 1), date(2018, 9, 30)),  # zone DE-AT-LU
        (date(2018, 10, 1), date(2018, 12, 31)),  # zone DE-LU
        (date(2019, 1, 1), date(2019, 2, 1)),
    ]


def test_slot_duration_hourly_then_quarter_hourly():
    from energy_briefing.facts import _slot_hours

    assert _slot_hours(24) == 1.0  # journée horaire normale
    assert _slot_hours(23) == 1.0  # passage à l'heure d'été
    assert _slot_hours(25) == 1.0  # passage à l'heure d'hiver
    assert _slot_hours(96) == 0.25  # quart d'heure (depuis octobre 2025)
    assert _slot_hours(92) == 0.25  # quart d'heure, passage à l'heure d'été


def test_insee_monthly_ttf_skips_empty_months():
    from energy_briefing.sources import insee

    rows = insee.parse((FIXTURES / "insee_ttf.xml").read_bytes())
    assert [(r["ts"].month, r["price"]) for r in rows] == [(8, 62.1), (9, 75.3), (10, 86.8)]
    assert {r["updated"].date().isoformat() for r in rows} == {"2026-11-24"}
    assert {(r["hub"], r["source"]) for r in rows} == {("TTF", "insee")}


def test_wordpress_boilerplate_is_removed_from_summaries():
    tail = " L’article Fusion : 39 minutes est apparu en premier sur L’EnerGeek ."
    assert news.strip_boilerplate("Un record mondial." + tail) == "Un record mondial."
    assert news.strip_boilerplate("Big. The post X appeared first on LNG Prime.") == "Big."
    assert news.strip_boilerplate("L'article de loi est voté.") == "L'article de loi est voté."
