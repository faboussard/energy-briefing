"""Les chiffres du jour, calculés en SQL sur QuestDB.

Le modèle ne calcule rien : on lui donne des faits déjà vérifiés (moyennes, écarts,
extrêmes) et il se contente de les rédiger. C'est la règle d'or pour éviter qu'un
modèle invente un chiffre.

Les journées sont celles de Paris : une journée de livraison d'électricité commence
à minuit heure locale (23 h UTC en hiver), d'où ALIGN TO CALENDAR TIME ZONE.
"""

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from energy_briefing import db
from energy_briefing.config import settings

PARIS = ZoneInfo("Europe/Paris")


def paris_today() -> date:
    return datetime.now(PARIS).date()


def paris_day(ts: datetime) -> date:
    return ts.replace(tzinfo=UTC).astimezone(PARIS).date()


def _pct(new: float | None, old: float | None) -> float | None:
    if new is None or old in (None, 0):
        return None
    return round((new - old) / abs(old) * 100, 1)


def _r(value: float | None, digits: int = 1) -> float | None:
    return None if value is None else round(value, digits)


def daily_power(zone: str, days: int) -> list[dict]:
    """Moyenne, minimum et maximum journaliers (journées de Paris)."""
    rows = db.query(
        """
        SELECT ts, avg(price_eur_mwh) avg, min(price_eur_mwh) min, max(price_eur_mwh) max,
               sum(CASE WHEN price_eur_mwh < 0 THEN 1 ELSE 0 END) negative_slots
        FROM power_prices
        WHERE zone = %s AND ts >= dateadd('d', %s, now())
        SAMPLE BY 1d ALIGN TO CALENDAR TIME ZONE 'Europe/Paris'
        ORDER BY ts
        """,
        (zone, -days - 1),
    )
    return [
        {
            "day": paris_day(r["ts"]).isoformat(),
            "avg": _r(r["avg"]),
            "min": _r(r["min"]),
            "max": _r(r["max"]),
            "negative_slots": r["negative_slots"],
        }
        for r in rows
    ]


def _extremes(zone: str, day: date) -> dict:
    """Heure (Paris) du prix le plus bas et du plus haut de la journée."""
    start = datetime(day.year, day.month, day.day, tzinfo=PARIS).astimezone(UTC)
    rows = db.query(
        """
        SELECT ts, price_eur_mwh FROM power_prices
        WHERE zone = %s AND ts >= %s AND ts < %s ORDER BY ts
        """,
        (zone, start.replace(tzinfo=None), (start + timedelta(days=1)).replace(tzinfo=None)),
    )
    if not rows:
        return {}
    low = min(rows, key=lambda r: r["price_eur_mwh"])
    high = max(rows, key=lambda r: r["price_eur_mwh"])

    def hour(ts: datetime) -> str:
        return ts.replace(tzinfo=UTC).astimezone(PARIS).strftime("%Hh%M")

    return {"low_at": hour(low["ts"]), "high_at": hour(high["ts"])}


def power_facts(zone: str, today: date) -> dict:
    series = {d["day"]: d for d in daily_power(zone, days=10)}
    day = lambda offset: series.get((today + timedelta(days=offset)).isoformat())  # noqa: E731
    current, previous, tomorrow = day(0), day(-1), day(1)
    current_avg = current["avg"] if current else None
    previous_avg = previous["avg"] if previous else None
    week = [series[k]["avg"] for k in series if k < today.isoformat()][-7:]
    week_avg = sum(week) / len(week) if week else None
    facts = {
        "zone": zone,
        "unit": "EUR/MWh",
        "today": {**current, **_extremes(zone, today)} if current else None,
        "yesterday_avg": previous_avg,
        "change_vs_yesterday_pct": _pct(current_avg, previous_avg),
        "avg_7_days_before": _r(week_avg),
        "change_vs_7d_pct": _pct(current_avg, week_avg),
        # Les prix de demain sont publiés vers 13 h : avant, ce champ est vide.
        "tomorrow": (
            {**tomorrow, **_extremes(zone, today + timedelta(days=1))} if tomorrow else None
        ),
    }
    if tomorrow:
        facts["tomorrow_vs_today_pct"] = _pct(tomorrow["avg"], current_avg)
    return facts


def gas_facts() -> dict:
    rows = db.query(
        "SELECT ts, close, source FROM gas_prices WHERE contract = 'TTF front-month' "
        "ORDER BY ts DESC LIMIT 6"
    )
    if not rows:
        return {}
    last, prev = rows[0], rows[1] if len(rows) > 1 else None
    return {
        "contract": "TTF front-month",
        "unit": "EUR/MWh",
        "source": last["source"],
        "last_session": last["ts"].date().isoformat(),
        "last_close": _r(last["close"], 2),
        "previous_close": prev and _r(prev["close"], 2),
        "change_vs_previous_pct": _pct(last["close"], prev and prev["close"]),
        "change_5_sessions_pct": _pct(last["close"], rows[-1]["close"]) if len(rows) == 6 else None,
    }


def storage_facts() -> list[dict]:
    facts = []
    for country in settings.storage_countries:
        rows = db.query(
            "SELECT ts, full_pct, gas_twh, injection_gwh, withdrawal_gwh FROM gas_storage "
            "WHERE country = %s ORDER BY ts DESC LIMIT 8",
            (country,),
        )
        if not rows:
            continue
        last = rows[0]
        week_ago = rows[7] if len(rows) == 8 else None
        year_ago = db.query(
            "SELECT full_pct FROM gas_storage WHERE country = %s AND ts <= dateadd('d', -365, %s) "
            "ORDER BY ts DESC LIMIT 1",
            (country, last["ts"]),
        )
        facts.append(
            {
                "country": country,
                "gas_day": last["ts"].date().isoformat(),
                "full_pct": _r(last["full_pct"], 2),
                "gas_twh": _r(last["gas_twh"]),
                "net_withdrawal_gwh": _r(
                    (last["withdrawal_gwh"] or 0) - (last["injection_gwh"] or 0)
                ),
                "full_pct_7_days_ago": _r(week_ago["full_pct"], 2) if week_ago else None,
                "full_pct_1_year_ago": _r(year_ago[0]["full_pct"], 2) if year_ago else None,
            }
        )
    return facts


def recent_news(hours: int = 48, limit: int = 15, keyword: str = "") -> list[dict]:
    sql = "SELECT ts, source, title, link, summary FROM news WHERE ts >= dateadd('h', %s, now())"
    params: list = [-hours]
    if keyword:
        sql += " AND (title ILIKE %s OR summary ILIKE %s)"
        params += [f"%{keyword}%", f"%{keyword}%"]
    sql += " ORDER BY ts DESC LIMIT %s"
    params.append(limit * 2)
    # Un même article peut revenir avec une nouvelle date de mise à jour ou une autre URL :
    # on garde la version la plus récente de chaque titre.
    articles, seen = [], set()
    for r in db.query(sql, params):
        if r["title"].lower() in seen:
            continue
        seen.add(r["title"].lower())
        published = r["ts"].replace(tzinfo=UTC).astimezone(PARIS)
        articles.append(
            {
                "published": published.strftime("%Y-%m-%d %H:%M"),
                "source": r["source"],
                "title": r["title"],
                "link": r["link"],
                "summary": r["summary"],
            }
        )
    return articles[:limit]


def snapshot(today: date | None = None) -> dict:
    today = today or paris_today()
    return {
        "date": today.isoformat(),
        "power": [power_facts(zone, today) for zone in settings.power_zones],
        "gas": gas_facts(),
        "storage": storage_facts(),
        "news": recent_news(),
    }
