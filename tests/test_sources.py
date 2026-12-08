"""Tests des parseurs, sur des réponses enregistrées dans tests/fixtures.

Aucun appel réseau, aucune base : uv run pytest
"""

import json
from datetime import UTC, datetime
from pathlib import Path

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


def test_rss_titles_are_plain_text():
    rows = news.parse((FIXTURES / "rss_cde.xml").read_bytes(), "Connaissance des Énergies")
    assert rows
    assert all("<" not in r["title"] and r["link"].startswith("http") for r in rows)
    assert all(len(r["summary"]) <= news.MAX_SUMMARY for r in rows)
