"""Page web : le point du jour, les chiffres clés, les graphiques et le fil d'actualité.

Lancer :  uv run energy web   puis ouvrir http://127.0.0.1:8000

La page est statique (static/index.html) et lit ces routes JSON. Le Markdown rédigé par
le modèle est converti en HTML côté serveur, sans HTML brut autorisé : un modèle qui
écrirait une balise <script> ne pourrait pas l'injecter dans la page.
"""

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from fastapi import FastAPI, Query
from fastapi.responses import FileResponse
from markdown_it import MarkdownIt

from energy_briefing import briefing, db, facts
from energy_briefing.config import settings

STATIC = Path(__file__).parent / "static"
markdown = MarkdownIt("js-default")  # js-default : HTML brut désactivé, liens javascript: refusés

app = FastAPI(title="Le Point Énergie")


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


@app.get("/api/config")
def config() -> dict:
    return {"chat_url": settings.chat_url, "zones": list(settings.power_zones)}


@app.get("/api/briefing")
def get_briefing(day: date | None = None) -> dict | None:
    result = briefing.latest(day)
    if result is None:
        return None
    return {**result, "html": markdown.render(result["content"])}


@app.get("/api/snapshot")
def snapshot() -> dict:
    data = facts.snapshot()
    data.pop("news")  # servi par /api/news
    return data


@app.get("/api/news")
def news(hours: int = Query(72, ge=1, le=720)) -> list[dict]:
    return facts.recent_news(hours=hours, limit=20)


@app.get("/api/power/daily")
def power_daily(days: int = Query(90, ge=7, le=365)) -> dict:
    return {zone: facts.daily_power(zone, days) for zone in settings.power_zones}


@app.get("/api/power/intraday")
def power_intraday() -> dict:
    """Courbe au pas de 15 min de la journée la plus récente publiée (demain après 13 h)."""
    last = db.query("SELECT max(ts) ts FROM power_prices")[0]["ts"]
    if last is None:
        return {"day": None, "series": {}}
    day = facts.paris_day(last)
    start = datetime(day.year, day.month, day.day, tzinfo=facts.PARIS).astimezone(UTC)
    rows = db.query(
        "SELECT ts, zone, price_eur_mwh FROM power_prices WHERE ts >= %s AND ts < %s ORDER BY ts",
        (start.replace(tzinfo=None), (start + timedelta(days=1)).replace(tzinfo=None)),
    )
    series: dict[str, list] = {}
    for r in rows:
        local = r["ts"].replace(tzinfo=UTC).astimezone(facts.PARIS)
        series.setdefault(r["zone"], []).append([local.strftime("%H:%M"), r["price_eur_mwh"]])
    return {"day": day.isoformat(), "series": series}


@app.get("/api/gas")
def gas(days: int = Query(90, ge=7, le=365)) -> list[dict]:
    rows = db.query(
        "SELECT ts, close FROM gas_prices WHERE contract = 'TTF front-month' "
        "AND ts >= dateadd('d', %s, now()) ORDER BY ts",
        (-days,),
    )
    return [{"day": r["ts"].date().isoformat(), "close": round(r["close"], 2)} for r in rows]


@app.get("/api/storage")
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
