"""Les chiffres du jour, calculés en SQL sur QuestDB.

Le modèle ne calcule rien : on lui donne des faits déjà vérifiés (moyennes, écarts,
extrêmes) et il se contente de les rédiger. C'est la règle d'or pour éviter qu'un
modèle invente un chiffre.

Les journées sont celles de Paris : une journée de livraison d'électricité commence
à minuit heure locale (23 h UTC en hiver), d'où ALIGN TO CALENDAR TIME ZONE.
"""

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from energy_briefing import db, stories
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


def paris_midnight_utc(day: date) -> datetime:
    """Minuit heure de Paris, en UTC naïf (le format des horodatages QuestDB)."""
    midnight = datetime(day.year, day.month, day.day, tzinfo=PARIS)
    return midnight.astimezone(UTC).replace(tzinfo=None)


def _slot_hours(slots_in_day: int) -> float:
    """Durée d'un créneau de prix, déduite du nombre de créneaux dans la journée.

    Prix horaires jusqu'au 30 septembre 2025 (23 à 25 créneaux selon les changements
    d'heure), au quart d'heure ensuite (92 à 100 créneaux). On ne mélange jamais les deux
    dans une même journée, et on n'interpole pas l'historique horaire en quarts d'heure.
    """
    return 1.0 if slots_in_day <= 25 else 0.25


def daily_power_range(zone: str, start: date, end: date) -> list[dict]:
    """Moyenne, minimum et maximum de chaque journée de Paris, de start à end inclus.

    La fenêtre commence à minuit heure de Paris : sinon le premier jour serait partiel
    et sa moyenne fausse.
    """
    rows = db.query(
        """
        SELECT ts, avg(price_eur_mwh) avg, min(price_eur_mwh) min, max(price_eur_mwh) max,
               sum(CASE WHEN price_eur_mwh < 0 THEN 1 ELSE 0 END) negative_slots,
               count() slots
        FROM power_prices
        WHERE zone = %s AND ts >= %s AND ts < %s
        SAMPLE BY 1d ALIGN TO CALENDAR TIME ZONE 'Europe/Paris'
        ORDER BY ts
        """,
        (zone, paris_midnight_utc(start), paris_midnight_utc(end + timedelta(days=1))),
    )
    return [
        {
            "day": paris_day(r["ts"]).isoformat(),
            "avg": _r(r["avg"]),
            "min": _r(r["min"], 2),  # 2 décimales : -0,01 €/MWh ne doit pas devenir -0,0
            "max": _r(r["max"], 2),
            "negative_hours": r["negative_slots"] * _slot_hours(r["slots"]),
        }
        for r in rows
    ]


def daily_power(zone: str, days: int) -> list[dict]:
    """Les `days` derniers jours, plus demain si les prix sont publiés."""
    today = paris_today()
    return daily_power_range(zone, today - timedelta(days=days), today + timedelta(days=1))


def summarize_days(
    days: list[dict], start: date | None = None, end: date | None = None
) -> dict | None:
    """Jour le plus cher, le moins cher et moyenne de la période : le modèle n'a rien à calculer.

    Avec start et end, liste aussi les journées absentes de la source.
    """
    if not days:
        return None
    present = {d["day"] for d in days}
    missing = []
    if start and end:
        n = (end - start).days + 1
        missing = [
            (start + timedelta(days=i)).isoformat()
            for i in range(n)
            if (start + timedelta(days=i)).isoformat() not in present
        ]
    high = max(days, key=lambda d: d["avg"])
    low = min(days, key=lambda d: d["avg"])
    return {
        "period": f"{days[0]['day']} -> {days[-1]['day']}",
        "days_count": len(days),
        "period_avg": _r(sum(d["avg"] for d in days) / len(days)),
        "highest_day": {"day": high["day"], "avg": high["avg"]},
        "lowest_day": {"day": low["day"], "avg": low["avg"]},
        "highest_slot": max(d["max"] for d in days),
        "lowest_slot": min(d["min"] for d in days),
        "negative_hours": sum(d["negative_hours"] for d in days),
        "missing_days": missing,
    }


def _extremes(zone: str, day: date) -> dict:
    """Heure (Paris) du prix le plus bas et du plus haut de la journée."""
    rows = db.query(
        """
        SELECT ts, price_eur_mwh FROM power_prices
        WHERE zone = %s AND ts >= %s AND ts < %s ORDER BY ts
        """,
        (zone, paris_midnight_utc(day), paris_midnight_utc(day + timedelta(days=1))),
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


MONTHS = (
    "janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre",
    "octobre", "novembre", "décembre",
)  # fmt: skip


def month_label(d: date) -> str:
    """2026-10-01 -> « octobre 2026 » : le modèle lit mieux une date écrite en toutes lettres."""
    return f"{MONTHS[d.month - 1]} {d.year}"


def gas_monthly_facts(hub: str = "TTF") -> dict:
    """Dernière moyenne mensuelle publiée par l'Insee, avec ses écarts déjà calculés."""
    rows = db.query(
        "SELECT ts, price, updated FROM gas_prices_monthly WHERE hub = %s "
        "ORDER BY ts DESC LIMIT 13",
        (hub,),
    )
    if not rows:
        return {}
    last = rows[0]
    month = last["ts"].date()
    prev = rows[1] if len(rows) > 1 else None
    year_ago = next(
        (r for r in rows if r["ts"].date() == date(month.year - 1, month.month, 1)), None
    )
    return {
        "hub": hub,
        "kind": "moyenne mensuelle (contrat à terme du mois suivant), pas un prix du jour",
        "month": month_label(month),
        "avg_eur_mwh": _r(last["price"]),
        "previous_month": prev and month_label(prev["ts"].date()),
        "previous_month_avg_eur_mwh": prev and _r(prev["price"]),
        "change_vs_previous_month_pct": _pct(last["price"], prev and prev["price"]),
        "same_month_last_year_avg_eur_mwh": year_ago and _r(year_ago["price"]),
        "change_vs_1_year_pct": _pct(last["price"], year_ago and year_ago["price"]),
        "source": "Insee",
        "source_updated": last["updated"].date().isoformat(),
    }


def gas_monthly(hub: str = "TTF", months: int | None = None) -> list[tuple[str, float]]:
    """Moyennes mensuelles [(AAAA-MM-01, €/MWh)], de la plus ancienne à la plus récente."""
    sql = "SELECT ts, price FROM gas_prices_monthly WHERE hub = %s ORDER BY ts DESC"
    params: list = [hub]
    if months:
        sql += " LIMIT %s"
        params.append(months)
    rows = db.query(sql, params)
    return [(r["ts"].date().isoformat(), round(r["price"], 1)) for r in reversed(rows)]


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
                "change_vs_7_days_pt": (
                    _r(last["full_pct"] - week_ago["full_pct"], 2) if week_ago else None
                ),
                "full_pct_1_year_ago": _r(year_ago[0]["full_pct"], 2) if year_ago else None,
                "change_vs_1_year_pt": (
                    _r(last["full_pct"] - year_ago[0]["full_pct"], 2) if year_ago else None
                ),
            }
        )
    return facts


def recent_news(
    hours: int = 48, limit: int = 15, keyword: str = "", sources: tuple[str, ...] = ()
) -> list[dict]:
    """sources : si non vide, seulement ces médias (le fil du site : médias spécialisés)."""
    sql = (
        "SELECT ts, source, lang, title, link, summary FROM news "
        "WHERE ts >= dateadd('h', %s, now())"
    )
    params: list = [-hours]
    if sources:
        sql += f" AND source IN ({', '.join(['%s'] * len(sources))})"
        params += list(sources)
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
                "lang": r["lang"],
                "title": r["title"],
                "link": r["link"],
                "summary": r["summary"],
            }
        )
    return articles[:limit]


def top_stories(days: int = 7, limit: int = 6) -> list[dict]:
    """Les sujets repris par le plus de médias sur `days` jours (voir stories.py)."""
    rows = db.query(
        "SELECT ts, source, lang, title, link FROM news "
        "WHERE ts >= dateadd('d', %s, now()) ORDER BY ts DESC LIMIT 2000",
        [-days],
    )
    articles, seen = [], set()
    for r in rows:
        if r["title"].lower() not in seen:
            seen.add(r["title"].lower())
            articles.append(r)
    result = stories.top_stories(articles, limit=limit)

    def paris(ts: datetime) -> str:
        return ts.replace(tzinfo=UTC).astimezone(PARIS).strftime("%Y-%m-%d %H:%M")

    for story in result:
        story["first"], story["last"] = paris(story["first"]), paris(story["last"])
    return result


def snapshot(today: date | None = None) -> dict:
    today = today or paris_today()
    return {
        "date": today.isoformat(),
        "power": [power_facts(zone, today) for zone in settings.power_zones],
        "gas": gas_facts() if settings.publish_ttf else {},
        "gas_monthly": gas_monthly_facts(),
        "storage": storage_facts(),
        # Sujets les plus repris (7 jours), sans le détail des articles : titre, lien, médias.
        "top_stories": [
            {k: v for k, v in story.items() if k != "articles"} for story in top_stories()
        ],
        "news": recent_news(),
    }


COMPARE_METRICS = {
    "power_FR": ("Électricité France", "€/MWh"),
    "power_DE": ("Électricité Allemagne", "€/MWh"),
    "ttf": ("Gaz TTF", "€/MWh"),
    "storage_FR": ("Stockages de gaz France", "%"),
    "storage_EU": ("Stockages de gaz UE", "%"),
}


def published_metrics() -> list[str]:
    return [m for m in COMPARE_METRICS if m != "ttf" or settings.publish_ttf]


def _rolling(points: list[tuple[str, float]], window: int) -> list[tuple[str, float]]:
    """Moyenne mobile : lisse l'effet semaine / week-end des prix de l'électricité."""
    out = []
    for i in range(len(points)):
        chunk = [v for _, v in points[max(0, i - window + 1) : i + 1]]
        out.append((points[i][0], round(sum(chunk) / len(chunk), 2)))
    return out


def _series(metric: str, start: date, end: date) -> list[tuple[str, float]]:
    if metric.startswith("power_"):
        days = daily_power_range(metric.split("_")[1], start, end)
        return _rolling([(d["day"], d["avg"]) for d in days], 7)
    if metric == "ttf":
        sql = (
            "SELECT ts, close v FROM gas_prices WHERE contract = 'TTF front-month' "
            "AND ts >= %s AND ts <= %s ORDER BY ts"
        )
        params = (start, end)
    else:
        sql = (
            "SELECT ts, full_pct v FROM gas_storage WHERE country = %s "
            "AND ts >= %s AND ts <= %s ORDER BY ts"
        )
        params = (metric.split("_")[1], start, end)
    return [(r["ts"].date().isoformat(), round(r["v"], 2)) for r in db.query(sql, params)]


def compare_year(metric: str, days: int = 365) -> dict:
    """Les `days` derniers jours face à la même période un an plus tôt.

    Électricité : décalage de 364 jours (52 semaines) pour comparer un lundi à un lundi,
    plus une moyenne mobile sur 7 jours. Gaz et stockages : même date calendaire (365 jours).
    """
    label, unit = COMPARE_METRICS[metric]
    shift = timedelta(days=364 if metric.startswith("power_") else 365)
    end = paris_today()
    start = end - timedelta(days=days)
    current = _series(metric, start, end)
    previous = [
        ((date.fromisoformat(d) + shift).isoformat(), v)
        for d, v in _series(metric, start - shift, end - shift)
    ]
    return {
        "metric": metric,
        "label": label,
        "unit": unit,
        "shift_days": shift.days,
        "smoothed": metric.startswith("power_"),
        "current": current,
        "previous": previous,
    }


def monthly_power(zone: str) -> list[tuple[str, float]]:
    """Prix moyen de chaque mois depuis le début de l'historique (2015), mois de Paris.

    Moyenne des créneaux du mois : tous les créneaux d'un mois ont la même durée (horaire
    jusqu'en septembre 2025, quart d'heure ensuite), c'est donc une moyenne pondérée par le
    temps. Le mois en cours est partiel. Agrégé dans QuestDB : 144 points transférés au lieu
    de 136 000 prix.
    """
    rows = db.query(
        """
        SELECT ts, avg(price_eur_mwh) avg FROM power_prices WHERE zone = %s
        SAMPLE BY 1M ALIGN TO CALENDAR TIME ZONE 'Europe/Paris'
        ORDER BY ts
        """,
        (zone,),
    )
    return [(paris_day(r["ts"]).isoformat(), round(r["avg"], 1)) for r in rows]


def weekly_storage(country: str) -> list[tuple[str, float]]:
    """Remplissage moyen des stockages de gaz par semaine, depuis 2015 (en %)."""
    rows = db.query(
        """
        SELECT ts, avg(full_pct) v FROM gas_storage WHERE country = %s
        SAMPLE BY 7d ALIGN TO CALENDAR
        ORDER BY ts
        """,
        (country,),
    )
    return [(r["ts"].date().isoformat(), round(r["v"], 2)) for r in rows]
