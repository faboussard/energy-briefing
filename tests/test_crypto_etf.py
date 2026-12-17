"""Bitcoin (flux temps réel, cours quotidien) et ETF : lecture des sources, écriture du flux,
faits transmis au modèle, routes du site, outils MCP, archive Parquet.

Les tests « qdb » tournent sur le QuestDB jetable de conftest ; les autres, sans base.
"""

import asyncio
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from conftest import wait_applied, wait_views, write
from fastapi.testclient import TestClient
from mcp.server.mcpserver.exceptions import ToolError

from energy_briefing import archive, briefing, db, facts, ingest, mcp_server, stream
from energy_briefing.sources import coingecko, yahoo_etf
from energy_briefing.web.app import app

FIXTURES = Path(__file__).parent / "fixtures"


def now_utc(minutes_ago: float = 0) -> datetime:
    return datetime.now(UTC) - timedelta(minutes=minutes_ago)


def trade(venue, pair, price, qty=1.0, trade_id=1, minutes_ago=1.0) -> dict:
    return {
        "ts": now_utc(minutes_ago),
        "venue": venue,
        "pair": pair,
        "side": "buy",
        "price": price,
        "qty": qty,
        "trade_id": trade_id,
    }


# --- Messages des plateformes ---------------------------------------------------------------


def test_kraken_trades_and_best_prices():
    trades, quotes = stream.kraken_parse(
        {
            "channel": "trade",
            "type": "update",
            "data": [
                {
                    "symbol": "BTC/EUR",
                    "side": "sell",
                    "price": 43540.5,
                    "qty": 0.25,
                    "ord_type": "market",
                    "trade_id": 42,
                    "timestamp": "2026-12-14T14:22:41.399982Z",
                }
            ],
        }
    )
    assert quotes == []
    assert trades == [
        {
            "ts": datetime(2026, 12, 14, 14, 22, 41, 399982, tzinfo=UTC),
            "venue": "kraken",
            "pair": "BTC-EUR",
            "side": "sell",
            "price": 43540.5,
            "qty": 0.25,
            "trade_id": 42,
        }
    ]
    ticker = {
        "symbol": "BTC/USD",
        "bid": 46800.0,
        "bid_qty": 1.5,
        "ask": 46801.0,
        "ask_qty": 0.5,
        "timestamp": "2026-12-14T14:24:50.899962Z",
    }
    _, quotes = stream.kraken_parse({"channel": "ticker", "type": "update", "data": [ticker]})
    assert quotes[0]["pair"] == "BTC-USD" and (quotes[0]["bid"], quotes[0]["ask"]) == (46800, 46801)
    # Un instantané sans horodatage n'est pas gardé (pas d'heure à lui donner).
    del ticker["timestamp"]
    assert stream.kraken_parse({"channel": "ticker", "type": "snapshot", "data": [ticker]}) == (
        [],
        [],
    )


def test_coinbase_side_is_the_taker_side():
    """Coinbase donne le sens de l'ordre qui attendait (maker) : on garde celui du taker."""
    trades, _ = stream.coinbase_parse(
        {
            "type": "match",
            "trade_id": 7,
            "side": "buy",
            "size": "0.004",
            "price": "46851.92",
            "product_id": "BTC-USD",
            "time": "2026-12-14T14:22:46.939099Z",
        }
    )
    assert (trades[0]["side"], trades[0]["price"], trades[0]["qty"]) == ("sell", 46851.92, 0.004)


def test_bitstamp_trade():
    trades, _ = stream.bitstamp_parse(
        {
            "event": "trade",
            "channel": "live_trades_btceur",
            "data": {
                "id": 9,
                "microtimestamp": "1797258208525000",
                "amount": 0.03,
                "price": 43500.0,
                "type": 1,
            },
        }
    )
    assert trades[0]["pair"] == "BTC-EUR" and trades[0]["side"] == "sell"
    assert trades[0]["ts"] == datetime.fromtimestamp(1797258208.525, UTC)


@pytest.mark.parametrize(
    "parse, message",
    [
        (stream.kraken_parse, {"method": "subscribe", "success": True, "result": {}}),
        (stream.kraken_parse, {"channel": "heartbeat"}),
        (stream.coinbase_parse, {"type": "heartbeat", "product_id": "BTC-USD"}),
        (stream.coinbase_parse, {"type": "subscriptions", "channels": []}),
        (stream.bitstamp_parse, {"event": "bts:subscription_succeeded", "channel": "x"}),
    ],
)
def test_service_messages_are_ignored(parse, message):
    assert parse(message) == ([], [])


def test_buffer_drops_beyond_its_limit(monkeypatch):
    monkeypatch.setattr(stream, "MAX_BUFFER", 2)
    buffer = stream.Buffer()
    buffer.add("kraken", ([{"t": 1}], [{"q": 1}]))
    buffer.add("kraken", ([{"t": 2}], []))  # tampon plein : perdu, et compté
    assert (len(buffer.trades), len(buffer.quotes), buffer.dropped) == (1, 1, 1)


def test_rows_are_kept_while_questdb_is_down(monkeypatch):
    """Base indisponible : les lignes restent en mémoire et partent au lot suivant."""
    monkeypatch.setattr(stream, "FLUSH_S", 0.01)
    written, calls = [], []

    class FlakyWriter:
        def write(self, trades, quotes):
            calls.append(len(trades))
            if len(calls) == 1:
                raise ConnectionError("QuestDB redémarre")
            written.extend(trades)

    async def scenario():
        buffer, stop = stream.Buffer(), asyncio.Event()
        buffer.add("kraken", ([{"id": 1}], []))
        task = asyncio.create_task(stream.run_writer(buffer, FlakyWriter(), stop, lambda m: None))
        await asyncio.sleep(0.05)
        buffer.add("kraken", ([{"id": 2}], []))
        await asyncio.sleep(0.05)
        stop.set()
        await task
        return buffer

    buffer = asyncio.run(scenario())
    assert written == [{"id": 1}, {"id": 2}] and buffer.written == 2 and buffer.dropped == 0


# --- Sources quotidiennes -------------------------------------------------------------------


def test_coingecko_keeps_one_row_per_day():
    payload = json.loads((FIXTURES / "coingecko_btc_eur.json").read_text())
    rows = coingecko.parse(payload, "BTC", "EUR")
    days = [r["ts"].date() for r in rows]
    assert days == sorted(set(days))  # une ligne par jour UTC, dans l'ordre
    assert len(rows) == 4  # 5 points : 4 à 0 h UTC, dont le dernier jour remplacé par l'heure
    assert rows[-1]["price"] == payload["prices"][-1][1]  # le dernier point connu du jour
    assert all(r["currency"] == "EUR" and r["asset"] == "BTC" for r in rows)


def test_coingecko_error_is_explicit():
    with pytest.raises(RuntimeError, match="CoinGecko"):
        coingecko.parse({"error": {"status": {"error_code": 10012}}}, "BTC", "EUR")


def test_yahoo_etf_closes_in_their_currency():
    rows = yahoo_etf.parse(json.loads((FIXTURES / "yahoo_etf_cac.json").read_text()), "CAC.PA")
    assert rows and all(r["currency"] == "EUR" and r["symbol"] == "CAC.PA" for r in rows)
    assert all(isinstance(r["close"], float) for r in rows)


# --- Point du jour : variations en toutes lettres -------------------------------------------


def test_trend_writes_the_direction_in_words():
    assert facts.trend(-29.7) == "baisse de 29,7 %"
    assert facts.trend(1.6) == "hausse de 1,6 %"
    assert facts.trend(0) == "stable (0,0 %)"
    assert facts.trend(None) is None


def test_bitcoin_and_etf_changes_reach_the_model_as_words():
    snapshot = {
        "date": "2026-12-14",
        "power": [],
        "gas": {},
        "storage": [],
        "bitcoin": {"price_eur": 43540, "change_30d_eur_pct": -29.7, "live": True},
        "etf": {
            "etfs": [{"symbol": "XLE", "change_1d_pct": 0.6}],
            "lowest_1d": {"symbol": "XLE", "change_1d_pct": 0.6},
        },
    }
    data = json.loads(briefing.build_prompt(snapshot).split("(JSON) :\n", 1)[1])
    assert data["bitcoin"] == {"price_eur": 43540, "change_30d_eur": "baisse de 29,7 %"}
    assert data["etf"]["etfs"][0]["change_1d"] == "hausse de 0,6 %"
    assert data["etf"]["lowest_1d"]["change_1d"] == "hausse de 0,6 %"  # la plus basse monte
    assert "-29.7" not in briefing.build_prompt(snapshot)


def test_empty_bitcoin_and_etf_blocks_are_not_sent():
    snapshot = {"date": "2026-12-14", "power": [], "gas": {}, "storage": [], "bitcoin": {}}
    data = json.loads(briefing.build_prompt({**snapshot, "etf": {}}).split("(JSON) :\n", 1)[1])
    assert "bitcoin" not in data and "etf" not in data


@pytest.mark.parametrize(
    "bitcoin, etf, sections",
    [
        (False, False, []),
        (True, False, ["### Bitcoin"]),
        (True, True, ["### Bitcoin", "### ETF"]),
    ],
)
def test_prompt_sections_follow_the_data(bitcoin, etf, sections):
    prompt = briefing.system_prompt(gas_monthly=True, bitcoin=bitcoin, etf=etf)
    found = [s for s in ("### Bitcoin", "### ETF") if s in prompt]
    assert found == sections
    assert ("300 à 500" in prompt) == bool(sections)


# --- Flux en base : écriture, vues, faits ---------------------------------------------------


def test_stream_writer_feeds_the_minute_views(qdb):
    writer = stream.Writer()
    writer.write(
        [
            trade("kraken", "BTC-EUR", 100.0, qty=1.0, trade_id=1, minutes_ago=3),
            trade("coinbase", "BTC-EUR", 104.0, qty=3.0, trade_id=1, minutes_ago=2),
            trade("kraken", "BTC-USD", 110.0, trade_id=2, minutes_ago=2),
        ],
        [
            {
                "ts": now_utc(2),
                "venue": "kraken",
                "pair": "BTC-EUR",
                "bid": 99.0,
                "bid_qty": 1.0,
                "ask": 101.0,
                "ask_qty": 1.0,
            }
        ],
    )
    writer.close()
    wait_views()

    live = facts.bitcoin_live()
    eur = live["pairs"]["BTC-EUR"]
    assert live["live"] is True
    assert eur["price"] == 103  # (100 x 1 + 104 x 3) / 4 : moyenne pondérée par les volumes
    assert eur["volume_24h_btc"] == 4.0 and eur["trades_24h"] == 2
    assert eur["gap_between_venues"] == 4  # 104 - 100
    assert eur["spread_bps"] == 200  # (101 - 99) / 100, en points de base
    assert live["window_hours"] < 1  # le flux couvre quelques minutes, pas 24 h

    summary = facts.bitcoin_facts()
    assert summary["price_eur"] == 103 and summary["live"] is True
    # Moins de 24 h de flux : ni variation ni statistiques « sur 24 h ».
    assert "change_24h_eur_pct" not in summary and "trades_24h" not in summary


def test_a_trade_sent_twice_is_stored_once(qdb):
    """Après une reconnexion, une plateforme peut renvoyer ses dernières transactions."""
    same = trade("kraken", "BTC-EUR", 100.0, trade_id=5)
    writer = stream.Writer()
    writer.write([same], [])
    writer.write([same], [])
    writer.close()
    wait_views()
    assert db.query("SELECT count() n FROM crypto_trades")[0]["n"] == 1


def daily_rows(currency: str, prices: list[float], end: date) -> list[dict]:
    start = end - timedelta(days=len(prices) - 1)
    return [
        {
            "ts": datetime(d.year, d.month, d.day, tzinfo=UTC),
            "asset": "BTC",
            "currency": currency,
            "price": p,
            "source": "test",
        }
        for d, p in ((start + timedelta(days=i), p) for i, p in enumerate(prices))
    ]


def test_bitcoin_facts_without_the_stream_use_the_daily_price(qdb):
    today = datetime.now(UTC).date()
    prices = [100.0 + i for i in range(31)]  # 100 il y a 30 jours ... 130 aujourd'hui
    write("crypto_daily", daily_rows("EUR", prices, today), ("asset", "currency", "source"))
    write("crypto_daily", daily_rows("USD", prices, today), ("asset", "currency", "source"))
    summary = facts.bitcoin_facts()
    assert summary["price_eur"] == 130 and summary["live"] is False
    assert summary["change_7d_eur_pct"] == facts._pct(130, 123)
    assert summary["change_30d_eur_pct"] == 30.0
    assert "change_24h_eur_pct" not in summary  # pas de flux : pas de « 24 h » approximatif
    assert summary["source"] == "CoinGecko (cours quotidien)"


def test_snapshot_survives_a_missing_bitcoin_table(qdb):
    db.query("DROP TABLE crypto_daily", admin=True)
    assert facts.snapshot()["bitcoin"] == {}


# --- ETF ------------------------------------------------------------------------------------


def etf_rows(symbol: str, closes: list[tuple[date, float]], currency="USD") -> list[dict]:
    return [
        {
            "ts": datetime(d.year, d.month, d.day, tzinfo=UTC),
            "symbol": symbol,
            "close": c,
            "currency": currency,
            "source": "test",
        }
        for d, c in closes
    ]


def test_etf_changes_and_extremes(qdb):
    last = datetime.now(UTC).date()
    year_end = date(last.year - 1, 12, 31)
    write(
        "etf_prices",
        etf_rows(
            "URTH",
            [
                (last - timedelta(days=365), 50.0),
                (year_end, 80.0),
                (last - timedelta(days=30), 90.0),
                (last - timedelta(days=1), 99.0),
                (last, 100.0),
            ],
        )
        + etf_rows("SPY", [(last - timedelta(days=1), 200.0), (last, 210.0)]),
        ("symbol", "currency", "source"),
    )
    result = facts.etf_facts()
    xle = next(e for e in result["etfs"] if e["symbol"] == "URTH")
    assert (xle["close"], xle["family"], xle["currency"]) == (100.0, "Monde", "USD")
    assert xle["change_1d_pct"] == facts._pct(100, 99)
    assert xle["change_1m_pct"] == facts._pct(100, 90)
    assert xle["change_1y_pct"] == 100.0
    if last > year_end + timedelta(days=1) and last - timedelta(days=30) > year_end:
        assert xle["change_ytd_pct"] == 25.0
    # Les deux montent : la plus basse variation reste une hausse, nommée comme telle.
    assert result["highest_1d"]["symbol"] == "SPY" and result["lowest_1d"]["symbol"] == "URTH"
    assert "best_1d" not in result and "worst_1d" not in result


def test_etf_history_is_base_100(qdb):
    last = datetime.now(UTC).date()
    write(
        "etf_prices",
        etf_rows("SPY", [(last - timedelta(days=10), 200.0), (last, 250.0)]),
        ("symbol", "currency", "source"),
    )
    assert facts.etf_history(365)["SPY"] == [
        [(last - timedelta(days=10)).isoformat(), 100.0],
        [last.isoformat(), 125.0],
    ]


# --- Or -------------------------------------------------------------------------------------


def test_gold_changes_and_one_year_extremes(qdb):
    last = datetime.now(UTC).date()
    rows = etf_rows(
        yahoo_etf.GOLD,
        [
            (last - timedelta(days=500), 5000.0),  # plus d'un an : hors du plus haut sur un an
            (last - timedelta(days=365), 2000.0),
            (last - timedelta(days=200), 3500.0),
            (last - timedelta(days=100), 1900.0),
            (last - timedelta(days=30), 3000.0),
            (last - timedelta(days=1), 3200.0),
            (last, 3300.0),
        ],
    )
    write("commodity_prices", rows, ("symbol", "currency", "source"))
    g = facts.gold_facts()
    assert g["close_usd_oz"] == 3300.0 and g["last_session"] == last.isoformat()
    assert g["change_1d_pct"] == facts._pct(3300, 3200)
    assert g["change_1m_pct"] == 10.0
    assert g["change_1y_pct"] == 65.0
    assert (g["high_1y_usd_oz"], g["high_1y_day"]) == (3500.0, (last - timedelta(200)).isoformat())
    assert (g["low_1y_usd_oz"], g["low_1y_day"]) == (1900.0, (last - timedelta(100)).isoformat())
    history = facts.gold_history(365)
    assert history["daily"][-1] == [last.isoformat(), 3300.0]
    # Fenêtre glissante de 365 jours : ni le point d'il y a 500 jours, ni celui d'il y a 365.
    assert len(history["daily"]) == 5
    assert history["monthly"]  # moyenne par mois, depuis le début


def test_gold_reaches_the_briefing_in_words():
    gold = {"close_usd_oz": 3300.0, "change_1d_pct": -1.2, "change_1y_pct": 65.0}
    prompt = briefing.build_prompt({"date": "2026-12-15", "storage": [], "gold": gold})
    assert "baisse de 1,2 %" in prompt and "hausse de 65,0 %" in prompt
    system = briefing.system_prompt(bitcoin=True, etf=True, gold=True)
    assert "le bitcoin, l'or et les ETF des grands indices" in system
    assert system.index("### Bitcoin") < system.index("### Or") < system.index("### ETF")
    assert "### Or" not in briefing.system_prompt()


# --- Routes du site et outils MCP -----------------------------------------------------------


def test_etf_page_is_hidden_unless_published(qdb, override):
    client = TestClient(app)
    assert client.get("/api/config").json()["publish_etf"] is False
    assert client.get("/api/etf").status_code == 404
    with pytest.raises(ToolError, match="pas publiés"):
        mcp_server.etf_prices()
    with pytest.raises(ToolError, match="ETF et de l'or ne sont pas publiés"):
        mcp_server.run_query("SELECT * FROM etf_prices")
    # L'or : même source, même réglage.
    assert client.get("/api/gold").status_code == 404
    with pytest.raises(ToolError, match="pas publiés"):
        mcp_server.run_query("SELECT * FROM commodity_prices")
    snap = facts.snapshot()
    assert snap["etf"] == {} and snap["gold"] == {}
    assert "gold" not in mcp_server.market_snapshot()

    override(publish_etf=True)
    assert client.get("/api/etf").status_code == 200
    assert client.get("/api/gold").json() == {"facts": {}, "daily": [], "monthly": []}


def test_bitcoin_routes_on_an_empty_database(qdb):
    client = TestClient(app)
    data = client.get("/api/bitcoin").json()
    assert data["facts"] == {} and data["live"] == {}
    assert "pipeline" not in data  # carte « Sous le capot » retirée du site
    assert client.get("/api/bitcoin/intraday?pair=BTC-USD").json()["series"] == {}
    assert client.get("/api/bitcoin/intraday?pair=ETH-USD").status_code == 422
    assert client.get("/api/bitcoin/activity").json() == {"trades": {}, "quotes": []}
    with pytest.raises(ToolError, match="bitcoin"):
        mcp_server.bitcoin_market()


# --- Ingestion et archive -------------------------------------------------------------------


def test_ingest_downloads_etfs_only_when_published(qdb, monkeypatch, override):
    called = []
    monkeypatch.setattr(ingest.energy_charts, "fetch", lambda *a: [])
    monkeypatch.setattr(ingest.news, "fetch", lambda skip: ([], []))
    monkeypatch.setattr(ingest.insee, "fetch", lambda since=None: [])
    monkeypatch.setattr(
        ingest.coingecko, "fetch", lambda days, currency, api_key="": called.append(currency) or []
    )
    monkeypatch.setattr(ingest.yahoo_etf, "fetch", lambda s, a, b: called.append(s) or [])

    ingest.run(days=1, today=date(2026, 12, 8))
    assert called == ["EUR", "USD"]  # bitcoin oui, ETF non (PUBLISH_ETF=false)

    called.clear()
    override(publish_etf=True)
    ingest.run(days=1, today=date(2026, 12, 8))
    assert called == ["EUR", "USD"] + [s for s, _, _ in yahoo_etf.ETFS] + [yahoo_etf.GOLD]


def test_closed_days_are_archived_as_parquet(qdb):
    today = datetime.now(UTC).date()
    old = trade("kraken", "BTC-EUR", 100.0, trade_id=1, minutes_ago=5 * 24 * 60)
    writer = stream.Writer()
    writer.write([old, trade("kraken", "BTC-EUR", 101.0, trade_id=2)], [])
    writer.close()
    wait_applied()

    assert archive.to_parquet(today) == 1  # la journée d'il y a 5 jours ; pas celle du jour
    wait_applied()  # table WAL : la conversion s'applique en différé, comme une écriture
    assert archive.to_parquet(today) == 0  # déjà convertie
    stats = archive.storage_stats()["crypto_trades"]
    assert (stats["rows"], stats["days"], stats["parquet_days"]) == (2, 2, 1)
    # Toujours lisible en SQL, comme avant la conversion.
    assert db.query("SELECT count() n FROM crypto_trades")[0]["n"] == 2
