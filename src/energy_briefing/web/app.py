"""Page web : le point du jour, les chiffres clés, les graphiques, l'actualité et le chat.

Lancer :  uv run energy web   puis ouvrir http://127.0.0.1:8000

La page est statique (static/index.html) et lit ces routes JSON. Le Markdown rédigé par
le modèle est converti en HTML côté serveur, sans HTML brut autorisé : un modèle qui
écrirait une balise <script> ne pourrait pas l'injecter dans la page.
"""

import asyncio
import functools
import logging
import mimetypes
import time
from contextlib import asynccontextmanager
from datetime import UTC, date, timedelta
from pathlib import Path
from typing import Literal

import httpx
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from markdown_it import MarkdownIt
from pydantic import BaseModel, Field

from energy_briefing import briefing, db, facts
from energy_briefing.answercache import AnswerCache
from energy_briefing.chat import EnergyBot
from energy_briefing.config import settings
from energy_briefing.llm import LLMUnavailable
from energy_briefing.ratelimit import ChatLimiter, Limited
from energy_briefing.sources import news as news_feeds
from energy_briefing.web import blog

STATIC = Path(__file__).parent / "static"
markdown = MarkdownIt("js-default")  # js-default : HTML brut désactivé, liens javascript: refusés
bot = EnergyBot()
answers = AnswerCache(ttl_s=settings.chat_cache_ttl_s)
limiter = ChatLimiter(
    per_ip_per_hour=settings.chat_per_ip_per_hour,
    daily_quota=settings.chat_daily_quota,
    max_concurrent=settings.chat_max_concurrent,
)
log = logging.getLogger("energy_briefing.web")
UNAVAILABLE = (
    "L'assistant est momentanément indisponible. Les données et le point du jour restent "
    "à jour ; réessaie plus tard."
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    if settings.chat_enabled:
        await bot.start()  # lance le serveur MCP une fois, au démarrage
    yield
    if settings.chat_enabled:
        await bot.stop()


app = FastAPI(
    title="Le Point Marché",
    lifespan=lifespan,
    # Documentation de l'API : en local seulement (API_DOCS=false en production).
    docs_url="/docs" if settings.api_docs else None,
    redoc_url="/redoc" if settings.api_docs else None,
    openapi_url="/openapi.json" if settings.api_docs else None,
)
# L'image Docker n'a pas la table des types MIME du système : on déclare celui des polices.
mimetypes.add_type("font/woff2", ".woff2")
app.mount("/fonts", StaticFiles(directory=STATIC / "fonts"), name="fonts")
app.mount("/img", StaticFiles(directory=STATIC / "img"), name="img")


# Cache des routes de données : {(route, arguments): (heure, résultat)}.
_api_cache: dict = {}


def cached(route):
    """Garde le résultat d'une route `api_cache_ttl_s` secondes, par jeu d'arguments.

    Les données changent une fois par jour : une minute de retard ne se voit pas, et un robot
    qui appelle le site en boucle ne déclenche plus une requête SQL à chaque appel. Les
    erreurs ne sont pas gardées. functools.wraps conserve la signature lue par FastAPI.
    """

    @functools.wraps(route)
    def wrapper(*args, **kwargs):
        ttl = settings.api_cache_ttl_s
        if ttl <= 0:
            return route(*args, **kwargs)
        key = (route.__name__, args, tuple(sorted(kwargs.items())))
        now = time.monotonic()
        hit = _api_cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
        value = route(*args, **kwargs)
        if len(_api_cache) >= 256:  # arguments bornés par les routes : ne devrait pas arriver
            _api_cache.clear()
        _api_cache[key] = (now, value)
        return value

    return wrapper


class Message(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=4000)


class ChatRequest(BaseModel):
    messages: list[Message] = Field(min_length=1, max_length=20)


# HEAD (en-têtes sans corps) accepté sur l'accueil et /healthz : les outils de surveillance
# (UptimeRobot...) s'en servent et prenaient le 405 pour une panne.
@app.api_route("/", methods=["GET", "HEAD"])
def index() -> HTMLResponse:
    return HTMLResponse(_index_html())


@functools.cache
def _index_html() -> str:
    """index.html avec ses balises de référencement (titre, adresse canonique, données
    structurées) et le nom de l'autrice : calculé une fois, les réglages ne changent pas."""
    page = (STATIC / "index.html").read_text(encoding="utf-8")
    return page.replace("<!--SEO-->", blog.home_head(), 1).replace(
        "<!--AUTHOR-->", blog.credit_html(), 1
    )


# Blog : pages rendues côté serveur, une adresse par article (indexables par Google).
@app.api_route("/blog", methods=["GET", "HEAD"])
def blog_index() -> HTMLResponse:
    return HTMLResponse(blog.index_page())


@app.get("/blog/rss.xml")
def blog_rss() -> Response:
    return Response(blog.rss_xml(), media_type="application/rss+xml; charset=utf-8")


@app.api_route("/blog/{slug}", methods=["GET", "HEAD"])
def blog_post(slug: str) -> HTMLResponse:
    post = blog.find(slug)  # nom validé (lettres, chiffres, tirets) : pas de chemin arbitraire
    if post is None:
        raise HTTPException(404, "Article introuvable")
    return HTMLResponse(blog.post_page(post))


@app.get("/robots.txt")
def robots() -> Response:
    return Response(blog.robots_txt(), media_type="text/plain; charset=utf-8")


@app.get("/sitemap.xml")
def sitemap() -> Response:
    return Response(blog.sitemap_xml(), media_type="application/xml; charset=utf-8")


@app.get("/api/config")
def config() -> dict:
    local = "127.0.0.1" in settings.llm_base_url or "localhost" in settings.llm_base_url
    return {
        "model": settings.llm_model,
        "local": local,
        "zones": list(settings.power_zones),
        "publish_ttf": settings.publish_ttf,
        "publish_etf": settings.publish_etf,
        "compare_metrics": facts.published_metrics(),
        "chat_enabled": settings.chat_enabled,
    }


def _last_power_ts():
    # Sur une table vide, QuestDB ne renvoie aucune ligne pour max(ts) (PostgreSQL : NULL).
    rows = db.query("SELECT max(ts) ts FROM power_prices")
    return rows[0]["ts"] if rows else None


@app.api_route("/healthz", methods=["GET", "HEAD"])
def healthz() -> dict:
    """État du site pour Docker et la surveillance : 503 si la base ne répond pas.

    Seule la connexion à la base compte : une base neuve, encore sans tables (avant la
    première ingestion), est « en bonne santé ». Le modèle n'est pas vérifié : le site doit
    rester servi PC éteint.
    """
    try:
        db.query("SELECT 1")
    except Exception as exc:  # noqa: BLE001
        log.error("healthz : base injoignable : %s", exc)
        raise HTTPException(503, "base de données injoignable") from exc
    status: dict = {"status": "ok", "last_power_price": None, "last_briefing": None}
    try:  # informatif seulement
        last = _last_power_ts()
        latest = briefing.latest()
        status["last_power_price"] = last.isoformat() if last else None
        status["last_briefing"] = latest["date"] if latest else None
    except Exception as exc:  # noqa: BLE001
        status["detail"] = f"données indisponibles : {type(exc).__name__}"
    return status


@app.post("/api/chat")
async def chat(request: ChatRequest, http: Request) -> dict:
    if not settings.chat_enabled:
        raise HTTPException(503, "L'assistant est désactivé sur ce site.")
    # Derrière Caddy, uvicorn (--proxy-headers) remplace l'adresse du proxy par celle du
    # visiteur, lue dans X-Forwarded-For.
    ip = http.client.host if http.client else "inconnue"
    history = [m.model_dump() for m in request.messages]
    key = AnswerCache.key(history, _data_version())
    cached = answers.get(key)
    if cached is not None:  # question fréquente : ni modèle, ni quota consommé
        return {**cached, "cached": True}
    try:
        async with limiter.slot(ip):
            result = await asyncio.wait_for(bot.ask(history), settings.chat_timeout_s)
    except Limited as exc:
        headers = {"Retry-After": str(exc.retry_after)}
        raise HTTPException(429, exc.message, headers=headers) from None
    except TimeoutError as exc:
        raise HTTPException(504, "La question a pris trop de temps : reformule-la.") from exc
    except (LLMUnavailable, httpx.HTTPError) as exc:
        # Le détail (adresse interne du modèle...) va dans les logs, pas au visiteur.
        log.warning("assistant indisponible : %s", exc)
        raise HTTPException(503, UNAVAILABLE) from exc
    response = {**result, "html": markdown.render(result["answer"])}
    # Seules les réponses appuyées sur la base (au moins un outil, aucun en erreur) sont
    # resservies à d'autres visiteurs.
    tools = result.get("tools") or []
    if result["answer"] and tools and not any(t["is_error"] for t in tools):
        answers.put(key, response)
    return {**response, "cached": False}


def _data_version() -> str:
    """Journée de Paris + dernier prix chargé : change dès qu'une ingestion apporte du neuf."""
    try:
        last = _last_power_ts()
    except Exception:  # noqa: BLE001 - base injoignable : le modèle répondra (ou pas) sans cache
        last = "?"
    return f"{facts.paris_today()}|{last}"


@app.get("/api/briefing")
@cached
def get_briefing(day: date | None = None) -> dict | None:
    result = briefing.latest(day)
    if result is None:
        return None
    return {**result, "html": markdown.render(result["content"])}


@app.get("/api/snapshot")
@cached
def snapshot() -> dict:
    data = facts.snapshot()
    data.pop("news")  # servi par /api/news
    data.pop("top_stories")  # servi par /api/top-stories
    return data


@app.get("/api/news")
@cached
def news(hours: int = Query(72, ge=1, le=720)) -> list[dict]:
    return facts.recent_news(hours=hours, limit=20, sources=news_feeds.SPECIALIZED)


@app.get("/api/news/themes")
@cached
def news_themes(days: int = Query(3, ge=1, le=14)) -> list[dict]:
    """Page Actualités : les deux plus grands sujets récents de chaque rubrique."""
    return facts.news_by_theme(days=days)


@app.get("/api/top-stories")
@cached
def top_stories(days: int = Query(7, ge=1, le=30)) -> list[dict]:
    return facts.top_stories(days=days)


@app.get("/api/power/daily")
@cached
def power_daily(days: int = Query(90, ge=7, le=365)) -> dict:
    return {zone: facts.daily_power(zone, days) for zone in settings.power_zones}


@app.get("/api/power/intraday")
@cached
def power_intraday() -> dict:
    """Courbe au pas de 15 min de la journée la plus récente publiée (demain après 13 h)."""
    last = _last_power_ts()
    if last is None:
        return {"day": None, "series": {}}
    day = facts.paris_day(last)
    rows = db.query(
        "SELECT ts, zone, price_eur_mwh FROM power_prices WHERE ts >= %s AND ts < %s ORDER BY ts",
        (facts.paris_midnight_utc(day), facts.paris_midnight_utc(day + timedelta(days=1))),
    )
    series: dict[str, list] = {}
    for r in rows:
        local = r["ts"].replace(tzinfo=UTC).astimezone(facts.PARIS)
        series.setdefault(r["zone"], []).append([local.strftime("%H:%M"), r["price_eur_mwh"]])
    return {"day": day.isoformat(), "series": series}


@app.get("/api/compare")
@cached
def compare(
    metric: Literal["power_FR", "power_DE", "ttf", "storage_FR", "storage_EU"] = "power_FR",
    days: int = Query(365, ge=30, le=730),
) -> dict:
    if metric not in facts.published_metrics():
        raise HTTPException(404, "Indicateur non publié.")
    return facts.compare_year(metric, days)


@app.get("/api/history")
@cached
def history() -> dict:
    """Historique long (depuis 2015) : prix mensuel de l'électricité en France, stockages
    de gaz par semaine (France et UE), prix mensuel du gaz TTF (Insee, avec sa date de mise
    à jour, à afficher avec la source)."""
    gas = facts.gas_monthly_facts()
    return {
        "power": {"FR": facts.monthly_power("FR")},
        "storage": {c: facts.weekly_storage(c) for c in ("FR", "EU")},
        "gas": {"TTF": facts.gas_monthly()},
        "gas_updated": gas.get("source_updated"),
    }


@app.get("/api/gas")
@cached
def gas(days: int = Query(90, ge=7, le=365)) -> list[dict]:
    if not settings.publish_ttf:
        return []  # source non redistribuable : rien n'est envoyé au navigateur
    rows = db.query(
        "SELECT ts, close FROM gas_prices WHERE contract = 'TTF front-month' "
        "AND ts >= dateadd('d', %s, now()) ORDER BY ts",
        (-days,),
    )
    return [{"day": r["ts"].date().isoformat(), "close": round(r["close"], 2)} for r in rows]


@app.get("/api/storage")
@cached
def storage(days: int = Query(90, ge=7, le=365)) -> dict:
    rows = db.query(
        "SELECT ts, country, full_pct FROM gas_storage "
        "WHERE ts >= dateadd('d', %s, now()) ORDER BY ts",
        (-days,),
    )
    result: dict[str, list] = {}
    for r in rows:
        result.setdefault(r["country"], []).append(
            {"day": r["ts"].date().isoformat(), "full_pct": r["full_pct"]}
        )
    return result


# --- Bitcoin ---------------------------------------------------------------------------------
# Le flux en direct arrive en continu : le cache de 60 s des routes fait office de rythme de
# rafraîchissement (la page relit ces routes chaque minute tant que la rubrique est ouverte).


@app.get("/api/bitcoin")
@cached
def bitcoin() -> dict:
    """Chiffres du jour, état du flux en direct et cours quotidien sur un an (EUR et USD)."""
    return {
        "facts": facts.bitcoin_facts(),
        "live": facts.bitcoin_live(),
        "daily": {c: facts.bitcoin_daily(c, 365) for c in ("EUR", "USD")},
    }


@app.get("/api/bitcoin/intraday")
@cached
def bitcoin_intraday(
    pair: Literal["BTC-EUR", "BTC-USD"] = "BTC-EUR", hours: int = Query(24, ge=1, le=72)
) -> dict:
    step = "5m" if hours <= 24 else "15m"
    return {"pair": pair, "step": step, "series": facts.bitcoin_intraday(pair, hours, step)}


@app.get("/api/bitcoin/activity")
@cached
def bitcoin_activity(hours: int = Query(48, ge=1, le=168)) -> dict:
    return facts.bitcoin_activity(hours)


# --- ETF -------------------------------------------------------------------------------------


@app.get("/api/etf")
@cached
def etf(days: int = Query(365, ge=30, le=1825)) -> dict:
    if not settings.publish_etf:  # source non redistribuable : rien n'est envoyé
        raise HTTPException(404, "Cours des ETF non publiés.")
    return {"summary": facts.etf_facts(), "history": facts.etf_history(days)}


# --- Or --------------------------------------------------------------------------------------


@app.get("/api/gold")
@cached
def gold() -> dict:
    """Cours de l'or : même source (Yahoo) et même réglage de publication que les ETF."""
    if not settings.publish_etf:
        raise HTTPException(404, "Cours de l'or non publié.")
    return {"facts": facts.gold_facts(), **facts.gold_history(365)}


@app.get("/api/agriculture")
@cached
def agriculture(days: int = Query(365, ge=90, le=1825)) -> dict:
    return facts.cereal_facts(days)
