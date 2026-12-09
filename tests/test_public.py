"""Mise en ligne : limites de l'assistant public, erreurs, santé, sauvegarde et restauration."""

import asyncio
import gzip
import json
from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest
from conftest import price_rows, wait_applied, write
from fastapi.testclient import TestClient

from energy_briefing import backup, briefing, chat, db
from energy_briefing.answercache import AnswerCache, normalize
from energy_briefing.llm import LLMUnavailable
from energy_briefing.ratelimit import ChatLimiter, Limited
from energy_briefing.web import app as web

# --- Limites (horloge simulée) -------------------------------------------------------------


class Clock:
    def __init__(self):
        self.now, self.day = 0.0, date(2026, 12, 8)

    def __call__(self):
        return self.now


def limiter(clock, per_ip=3, daily=100, concurrent=5):
    return ChatLimiter(per_ip, daily, concurrent, clock=clock, today=lambda: clock.day)


async def ask(lim, ip):
    async with lim.slot(ip):
        pass


def test_per_ip_hourly_limit_is_a_sliding_window():
    clock = Clock()
    lim = limiter(clock)
    for _ in range(3):
        asyncio.run(ask(lim, "1.1.1.1"))
    with pytest.raises(Limited, match="3 questions par heure") as refused:
        asyncio.run(ask(lim, "1.1.1.1"))
    assert refused.value.retry_after == 3601
    asyncio.run(ask(lim, "2.2.2.2"))  # une autre adresse n'est pas concernée
    clock.now = 3600  # une heure après la première question : une place se libère
    asyncio.run(ask(lim, "1.1.1.1"))


def test_daily_quota_resets_the_next_day():
    clock = Clock()
    lim = limiter(clock, daily=2)
    asyncio.run(ask(lim, "1.1.1.1"))
    asyncio.run(ask(lim, "2.2.2.2"))
    with pytest.raises(Limited, match="quota"):
        asyncio.run(ask(lim, "3.3.3.3"))
    clock.day = date(2026, 12, 9)
    asyncio.run(ask(lim, "3.3.3.3"))


def test_one_question_at_a_time_per_ip_and_global_concurrency():
    async def scenario():
        lim = limiter(Clock(), concurrent=2)
        async with lim.slot("1.1.1.1"):
            with pytest.raises(Limited, match="déjà en cours"):
                await ask(lim, "1.1.1.1")
            async with lim.slot("2.2.2.2"):
                with pytest.raises(Limited, match="sollicité"):
                    await ask(lim, "3.3.3.3")
        await ask(lim, "1.1.1.1")  # place libérée à la sortie, même après une erreur

    asyncio.run(scenario())


# --- Route du chat (modèle simulé, sans base) ---------------------------------------------


@pytest.fixture
def chat_client(monkeypatch):
    monkeypatch.setattr(web, "limiter", limiter(Clock(), per_ip=2))
    monkeypatch.setattr(web, "answers", AnswerCache(ttl_s=0))  # pas de cache, sauf test dédié
    monkeypatch.setattr(web, "_data_version", lambda: "2026-12-08|v1")
    return TestClient(web.app)


QUESTION = {"messages": [{"role": "user", "content": "Prix de demain ?"}]}


def test_chat_returns_429_with_retry_after(chat_client, monkeypatch):
    async def answer(history):
        return {"answer": "**214,2 €/MWh**", "tools": []}

    monkeypatch.setattr(web.bot, "ask", answer)
    for _ in range(2):
        assert chat_client.post("/api/chat", json=QUESTION).json()["html"].startswith("<p><strong>")
    refused = chat_client.post("/api/chat", json=QUESTION)
    assert refused.status_code == 429
    assert "par heure" in refused.json()["detail"] and int(refused.headers["Retry-After"]) > 0


def test_unreachable_model_gives_a_generic_message(chat_client, monkeypatch):
    async def down(history):
        raise LLMUnavailable("Le modèle ne répond pas sur http://10.8.0.2:11434/v1.")

    monkeypatch.setattr(web.bot, "ask", down)
    response = chat_client.post("/api/chat", json=QUESTION)
    assert response.status_code == 503
    assert "10.8.0.2" not in response.text  # adresse interne jamais montrée au visiteur
    assert "momentanément indisponible" in response.json()["detail"]


def test_slow_answer_times_out(chat_client, monkeypatch, override):
    override(chat_timeout_s=0.05)

    async def slow(history):
        await asyncio.sleep(5)

    monkeypatch.setattr(web.bot, "ask", slow)
    assert chat_client.post("/api/chat", json=QUESTION).status_code == 504


def test_frequent_question_is_served_from_cache_without_quota(chat_client, monkeypatch):
    monkeypatch.setattr(web, "answers", AnswerCache(ttl_s=3600))
    monkeypatch.setattr(web, "limiter", limiter(Clock(), per_ip=3))
    calls = []

    async def answer(history):
        calls.append(history)
        return {
            "answer": "**214,2 €/MWh**",
            "tools": [{"tool": "market_snapshot", "is_error": False}],
        }

    monkeypatch.setattr(web.bot, "ask", answer)
    same = {"messages": [{"role": "user", "content": "  prix de DEMAIN "}]}
    first = chat_client.post("/api/chat", json=QUESTION).json()
    # Quota de 3 par heure : sans cache, la 4e question serait refusée.
    for _ in range(4):
        again = chat_client.post("/api/chat", json=same).json()
        assert again["cached"] is True and again["html"] == first["html"]
    assert len(calls) == 1 and first["cached"] is False

    # Une question de suivi dépend de la conversation : jamais servie depuis le cache.
    follow_up = {
        "messages": [
            *QUESTION["messages"],
            {"role": "assistant", "content": "214,2 €/MWh"},
            {"role": "user", "content": "Prix de demain ?"},
        ]
    }
    assert chat_client.post("/api/chat", json=follow_up).json()["cached"] is False

    # Nouvelles données (prix de demain chargés) : nouvelle réponse.
    monkeypatch.setattr(web, "_data_version", lambda: "2026-12-08|v2")
    assert chat_client.post("/api/chat", json=QUESTION).json()["cached"] is False
    assert len(calls) == 3


def test_answer_cache_expires_and_evicts():
    clock = Clock()
    cache = AnswerCache(ttl_s=60, max_entries=2, clock=clock)
    keys = [AnswerCache.key([{"role": "user", "content": q}], "v") for q in "abc"]
    for k in keys[:2]:
        cache.put(k, {"answer": k[1]})
    clock.now = 61
    assert cache.get(keys[0]) is None  # expirée
    cache.put(keys[0], {"answer": "a"})
    cache.put(keys[2], {"answer": "c"})  # 3 entrées pour 2 places : la plus ancienne sort
    assert cache.get(keys[1]) is None and cache.get(keys[2]) == {"answer": "c"}
    assert normalize("Quel est le prix du gaz ?") == normalize("quel est le PRIX du gaz")


def test_chat_can_be_disabled(chat_client, override):
    override(chat_enabled=False)
    assert chat_client.post("/api/chat", json=QUESTION).status_code == 503
    assert chat_client.get("/api/config").json()["chat_enabled"] is False


def test_public_mode_hides_sql_tools(override):
    tools = [
        SimpleNamespace(name=n, description="", input_schema={})
        for n in ("market_snapshot", "run_query", "list_tables", "describe_table")
    ]
    assert len(chat.openai_tools(tools)) == 4
    override(chat_sql_tools=False)
    assert [t["function"]["name"] for t in chat.openai_tools(tools)] == ["market_snapshot"]


# --- Santé, sauvegarde, restauration (QuestDB jetable) ------------------------------------


def test_healthz(qdb):
    client = TestClient(web.app)
    assert client.get("/healthz").json() == {
        "status": "ok",
        "last_power_price": None,
        "last_briefing": None,
    }
    write("power_prices", price_rows("FR", datetime(2026, 12, 8, 23, tzinfo=UTC), [1.0]), ("zone",))
    assert client.get("/healthz").json()["last_power_price"] == "2026-12-08T23:00:00"


def test_head_requests_for_monitoring(qdb):
    """Les outils de surveillance envoient HEAD : 200 sans corps, et non 405."""
    client = TestClient(web.app)
    for path in ("/", "/healthz"):
        response = client.head(path)
        assert response.status_code == 200 and response.content == b""


def test_healthz_on_a_new_database_without_tables(qdb):
    """Premier déploiement : tables pas encore créées, le site doit quand même démarrer."""
    for row in db.query("SELECT table_name FROM tables()", admin=True):
        db.query(f'DROP TABLE "{row["table_name"]}"', admin=True)
    response = TestClient(web.app).get("/healthz")
    assert response.status_code == 200 and "indisponibles" in response.json()["detail"]


def test_healthz_reports_a_dead_database(questdb, override):
    override(qdb_pg_port=1, qdb_connect_timeout_s=1)
    assert TestClient(web.app).get("/healthz").status_code == 503


def test_backup_then_restore_on_an_empty_database(qdb, tmp_path):
    write(
        "briefings",
        [
            {
                "ts": datetime(2026, 12, 8, tzinfo=UTC),
                "model": "qwen3:8b",
                "created_at": datetime(2026, 12, 8, 6, 1, 2, 345678, tzinfo=UTC),
                "content": "## Titre « accentué »",
                "facts": json.dumps({"date": "2026-12-08"}),
            }
        ],
        ("model",),
    )
    article = {
        "ts": datetime(2026, 12, 8, 7, tzinfo=UTC),
        "source": "L'EnerGeek",
        "lang": "fr",
        "title": "Titre",
        "link": "https://example.org/a",
        "summary": None,
    }
    write("news", [article], ("source", "lang"))

    folder = backup.export(tmp_path, log=lambda _: None)
    with gzip.open(folder / "briefings.jsonl.gz", "rt") as f:
        assert json.loads(f.readline())["content"] == "## Titre « accentué »"

    for table in backup.TABLES:  # perte totale de la base
        db.query(f"DROP TABLE {table}", admin=True)
    db.migrate(replay=True)
    assert backup.restore(folder, log=lambda _: None) == {
        "briefings": 1,
        "news": 1,
        "ingest_runs": 0,
    }
    wait_applied()

    restored = briefing.latest()
    assert restored["content"] == "## Titre « accentué »"
    assert restored["created_at"] == "2026-12-08T06:01:02.345678+00:00"  # à la microseconde
    news = db.query("SELECT source, link, summary FROM news")
    assert news == [{"source": "L'EnerGeek", "link": "https://example.org/a", "summary": None}]


def test_backup_keeps_only_the_most_recent(qdb, tmp_path):
    for day in ("2026-11-01", "2026-11-02", "2026-11-03"):
        (tmp_path / day).mkdir()
    backup.export(tmp_path, keep=2, log=lambda _: None)
    assert len([p for p in tmp_path.iterdir()]) == 2


def test_mcp_server_gets_database_settings_but_no_api_keys(monkeypatch):
    monkeypatch.setenv("QDB_HOST", "questdb")
    monkeypatch.setenv("QDB_READONLY_PASSWORD", "secret")
    monkeypatch.setenv("LLM_API_KEY", "sk-xxx")
    monkeypatch.setenv("AGSI_API_KEY", "abc")
    env = chat.mcp_env()
    assert env["QDB_HOST"] == "questdb" and env["QDB_READONLY_PASSWORD"] == "secret"
    assert "LLM_API_KEY" not in env and "AGSI_API_KEY" not in env
    assert "PATH" in env


def test_answer_without_tool_is_not_cached(chat_client, monkeypatch):
    monkeypatch.setattr(web, "answers", AnswerCache(ttl_s=3600))

    async def answer(history):
        return {"answer": "Le TTF est le marché du gaz néerlandais.", "tools": []}

    monkeypatch.setattr(web.bot, "ask", answer)
    for _ in range(2):
        assert chat_client.post("/api/chat", json=QUESTION).json()["cached"] is False


# --- Garde-fou : pas de chiffre sans outil (modèle simulé) ---------------------------------


def scripted_bot(replies):
    """Bot dont le « modèle » renvoie les messages prévus, et dont les outils répondent ok."""
    bot = chat.EnergyBot()
    bot.tools = [{"type": "function", "function": {"name": "gas_monthly_prices"}}]
    sent = []

    async def fake_chat(messages):
        sent.append(list(messages))
        return replies.pop(0)

    async def fake_tool(name, arguments):
        return '{"latest": {"month": "octobre 2026", "avg_eur_mwh": 86.8}}', False

    bot._chat, bot._call_tool = fake_chat, fake_tool
    return bot, sent


TOOL_CALL = {
    "content": None,
    "tool_calls": [{"id": "1", "function": {"name": "gas_monthly_prices", "arguments": "{}"}}],
}


def test_figure_without_tool_call_is_sent_back_to_the_model():
    bot, sent = scripted_bot(
        [
            {"content": "Le gaz vaut 65,2 €/MWh en novembre 2026."},  # inventé, sans outil
            TOOL_CALL,
            {"content": "En octobre 2026, le TTF a valu en moyenne 86,8 €/MWh (Insee)."},
        ]
    )
    result = asyncio.run(bot.ask([{"role": "user", "content": "Prix du gaz ?"}]))
    assert "86,8" in result["answer"] and "65,2" not in result["answer"]
    assert sent[1][-1]["content"] == chat.UNGROUNDED


def test_repeated_ungrounded_figures_are_never_shown():
    bot, _ = scripted_bot([{"content": "65,2 €/MWh."}, {"content": "Environ 65 €/MWh."}])
    result = asyncio.run(bot.ask([{"role": "user", "content": "Prix du gaz ?"}]))
    assert result["answer"] == chat.NOT_FOUND


def test_answer_without_figures_needs_no_tool():
    bot, sent = scripted_bot([{"content": "Le TTF est le marché de gros du gaz aux Pays-Bas."}])
    result = asyncio.run(bot.ask([{"role": "user", "content": "C'est quoi le TTF ?"}]))
    assert result["answer"].startswith("Le TTF") and len(sent) == 1


# --- Cache des routes de données ------------------------------------------------------------


def test_data_routes_are_cached(monkeypatch, override):
    """Deux appels rapprochés : une seule lecture de la base ; un autre argument, une autre."""
    override(api_cache_ttl_s=60)
    monkeypatch.setattr(web, "_api_cache", {})
    calls = []
    monkeypatch.setattr(web.facts, "top_stories", lambda days: calls.append(days) or [])
    client = TestClient(web.app)
    assert client.get("/api/top-stories").json() == []
    assert client.get("/api/top-stories").json() == []
    assert client.get("/api/top-stories?days=3").status_code == 200
    assert calls == [7, 3]


def test_data_route_errors_are_not_cached(monkeypatch, override):
    override(api_cache_ttl_s=60)
    monkeypatch.setattr(web, "_api_cache", {})
    calls = []

    def flaky(days):
        calls.append(days)
        if len(calls) == 1:
            raise RuntimeError("base injoignable")
        return []

    monkeypatch.setattr(web.facts, "top_stories", flaky)
    client = TestClient(web.app, raise_server_exceptions=False)
    assert client.get("/api/top-stories").status_code == 500
    assert client.get("/api/top-stories").json() == []
    assert calls == [7, 7]
