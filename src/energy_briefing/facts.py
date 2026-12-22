"""Les chiffres du jour, calculés en SQL sur QuestDB.

Le modèle ne calcule rien : on lui donne des faits déjà vérifiés (moyennes, écarts,
extrêmes) et il se contente de les rédiger. C'est la règle d'or pour éviter qu'un
modèle invente un chiffre.

Les journées sont celles de Paris : une journée de livraison d'électricité commence
à minuit heure locale (23 h UTC en hiver), d'où ALIGN TO CALENDAR TIME ZONE.
"""

import logging
import statistics
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import psycopg

from energy_briefing import db, stories
from energy_briefing.config import settings
from energy_briefing.sources.eu_cereals import SERIES as CEREAL_SERIES

PARIS = ZoneInfo("Europe/Paris")
log = logging.getLogger("energy_briefing.facts")


def paris_today() -> date:
    return datetime.now(PARIS).date()


def cereal_facts(days: int = 365, as_of: date | None = None) -> dict:
    """Trois prix physiques hebdomadaires français, par marché et produit."""
    as_of = as_of or paris_today()
    first = datetime.combine(as_of - timedelta(days=days), datetime.min.time())
    end = datetime.combine(as_of + timedelta(days=1), datetime.min.time())
    rows = db.query(
        "SELECT ts, product, market, price_eur_t, updated FROM cereal_prices "
        "WHERE ts >= %s AND ts < %s ORDER BY ts",
        (first, end),
    )
    labels = {code: name for code, name in CEREAL_SERIES.values()}
    series = {
        code: {"name": name, "market": name.split(" · ")[-1], "points": [], "latest": None}
        for code, name in CEREAL_SERIES.values()
    }
    for row in rows:
        item = series.get(row["product"])
        if item is None or row["market"] != item["market"]:
            continue
        point = [row["ts"].date().isoformat(), round(row["price_eur_t"], 2)]
        item["points"].append(point)
        item["latest"] = {
            "week": point[0],
            "price_eur_t": point[1],
            "updated": row["updated"].date().isoformat(),
        }
    for item in series.values():
        item["observations"] = len(item["points"])
    return {
        "series": series,
        "unit": "€/tonne",
        "frequency": "weekly",
        "source": "Commission européenne · Agri-food Data Portal",
        "labels": labels,
    }


def cereal_brief_facts(as_of: date | None = None) -> dict:
    """Faits compacts et datés pour le point du jour ; aucune extrapolation quotidienne."""
    as_of = as_of or paris_today()
    series = cereal_facts(days=400, as_of=as_of)["series"]
    products = []
    for code, item in series.items():
        points = item["points"]
        if not points:
            continue
        latest = item["latest"]
        previous = points[-2] if len(points) > 1 else None
        products.append(
            {
                "product": code,
                "name": item["name"],
                "week": latest["week"],
                "price_eur_t": latest["price_eur_t"],
                "age_days": (as_of - date.fromisoformat(latest["week"])).days,
                "previous_week": previous[0] if previous else None,
                "change_since_previous_pct": _pct(latest["price_eur_t"], previous[1])
                if previous
                else None,
            }
        )
    return (
        {"frequency": "hebdomadaire", "unit": "€/tonne", "products": products} if products else {}
    )


def paris_day(ts: datetime) -> date:
    return ts.replace(tzinfo=UTC).astimezone(PARIS).date()


def _pct(new: float | None, old: float | None) -> float | None:
    if new is None or old in (None, 0):
        return None
    return round((new - old) / abs(old) * 100, 1)


def _r(value: float | None, digits: int = 1) -> float | None:
    return None if value is None else round(value, digits)


def trend(pct: float | None) -> str | None:
    """-29.7 -> « baisse de 29,7 % » : le sens écrit en toutes lettres. Un petit modèle se
    trompe parfois de sens devant un nombre signé (« en hausse de 29,7 % » pour -29,7)."""
    if pct is None:
        return None
    if pct == 0:
        return "stable (0,0 %)"
    return f"{'hausse' if pct > 0 else 'baisse'} de {abs(pct):.1f} %".replace(".", ",")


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


# --- Or --------------------------------------------------------------------------------------


def gold_facts() -> dict:
    """Dernier cours de l'or (dollars par once troy) et ses variations, plus le plus haut et
    le plus bas de l'année écoulée avec leur date : tout est calculé ici."""
    from energy_briefing.sources.yahoo_etf import GOLD

    rows = db.query(
        "SELECT ts, close FROM commodity_prices WHERE symbol = %s "
        "AND ts >= dateadd('d', -400, now()) ORDER BY ts",
        (GOLD,),
    )
    if not rows:
        return {}
    series = [(r["ts"].date(), r["close"]) for r in rows]
    last_day, last = series[-1]
    prev = series[-2][1] if len(series) > 1 else None
    year = [(d, c) for d, c in series if d > last_day - timedelta(days=365)]
    high = max(year, key=lambda x: x[1])
    low = min(year, key=lambda x: x[1])
    return {
        "source": "Yahoo Finance, contrat à terme COMEX le plus proche (indicatif)",
        "unit": "dollars par once troy (31,1 g)",
        "last_session": last_day.isoformat(),
        "close_usd_oz": _r(last, 1),
        "change_1d_pct": _pct(last, prev),
        "change_1m_pct": _pct(last, _close_on_or_before(series, last_day - timedelta(30))),
        "change_ytd_pct": _pct(last, _close_on_or_before(series, date(last_day.year - 1, 12, 31))),
        "change_1y_pct": _pct(last, _close_on_or_before(series, last_day - timedelta(365))),
        "high_1y_usd_oz": _r(high[1], 1),
        "high_1y_day": high[0].isoformat(),
        "low_1y_usd_oz": _r(low[1], 1),
        "low_1y_day": low[0].isoformat(),
    }


def gold_history(days: int = 365) -> dict:
    """Clôtures quotidiennes sur `days` jours et moyenne de chaque mois depuis 2015."""
    from energy_briefing.sources.yahoo_etf import GOLD

    daily = db.query(
        "SELECT ts, close FROM commodity_prices WHERE symbol = %s "
        "AND ts >= dateadd('d', %s, now()) ORDER BY ts",
        (GOLD, -days),
    )
    monthly = db.query(
        "SELECT ts, avg(close) avg FROM commodity_prices WHERE symbol = %s "
        "SAMPLE BY 1M ALIGN TO CALENDAR ORDER BY ts",
        (GOLD,),
    )
    return {
        "daily": [[r["ts"].date().isoformat(), round(r["close"], 1)] for r in daily],
        "monthly": [[r["ts"].date().isoformat(), round(r["avg"], 1)] for r in monthly],
    }


def news_by_theme(days: int = 3, per_theme: int = 2) -> list[dict]:
    """Page Actualités : les plus grands sujets récents de chaque rubrique (stories.by_theme),
    avec le chapô de l'article principal."""
    from energy_briefing.sources.news import SPECIALIZED, strip_boilerplate

    rows = db.query(
        "SELECT ts, source, lang, title, link, summary FROM news "
        "WHERE ts >= dateadd('d', %s, now()) ORDER BY ts DESC LIMIT 3000",
        [-days],
    )
    articles, seen = [], set()
    for r in rows:
        if r["title"].lower() not in seen:
            seen.add(r["title"].lower())
            articles.append(r)
    result = stories.by_theme(articles, specialized=SPECIALIZED, per_theme=per_theme)

    def paris(ts: datetime) -> str:
        return ts.replace(tzinfo=UTC).astimezone(PARIS).strftime("%Y-%m-%d %H:%M")

    for group in result:
        for story in group["stories"]:
            story["first"], story["last"] = paris(story["first"]), paris(story["last"])
            # Articles déjà en base, enregistrés avant le nettoyage du chapô à l'ingestion.
            story["summary"] = strip_boilerplate(story["summary"])
    return result


# --- Faits marquants ---------------------------------------------------------------------------
#
# Le titre du point du jour annonce le fait le plus marquant, toutes rubriques confondues. Une
# variation brute ne suffit pas à comparer des marchés : l'électricité varie de 20 % d'un jour à
# l'autre sans que ce soit rare, l'or rarement de plus de 2 %. On mesure donc chaque variation
# du jour à l'aune de la variation quotidienne habituelle du même marché (écart type des
# variations sur un an) : 3 fois l'habituel est plus marquant que 1,2 fois, quel que soit le marché.

MIN_HISTORY = 30  # variations nécessaires pour juger de ce qui est habituel


def _unusual(values: list[float], relative: bool) -> tuple[float, float] | None:
    """(variation du dernier jour, multiple de la variation habituelle), ou None.

    relative : variation en % (cours) ; sinon en valeur (électricité en €/MWh, qui peut
    approcher de zéro ou devenir négative, ce qui rend un pourcentage trompeur)."""
    if relative:
        changes = [(b - a) / abs(a) * 100 for a, b in zip(values, values[1:], strict=False) if a]
    else:
        changes = [b - a for a, b in zip(values, values[1:], strict=False)]
    if len(changes) <= MIN_HISTORY:
        return None
    usual = statistics.pstdev(changes[:-1])
    if not usual:
        return None
    return changes[-1], abs(changes[-1]) / usual


def _closes(table: str, symbol: str, days: int = 400) -> list[tuple[date, float]]:
    rows = db.query(
        f"SELECT ts, close FROM {table} WHERE symbol = %s "  # table : liste fixe, pas une saisie
        "AND ts >= dateadd('d', %s, now()) ORDER BY ts",
        (symbol, -days),
    )
    return [(r["ts"].date(), r["close"]) for r in rows]


def highlights(today: date | None = None, limit: int = 3) -> list[dict]:
    """Les mouvements les plus inhabituels du jour, du plus au moins marquant : électricité,
    bitcoin, or et ETF. Tout est calculé ici ; le modèle n'a qu'à choisir le premier."""
    today = today or paris_today()
    moves = []  # (multiple, fait)

    def add(
        market: str, day: str, values: list[float], relative: bool, unit: str = "", name: str = ""
    ) -> None:
        result = _unusual(values, relative)
        if result is None:
            return
        change, multiple = result
        # name : nom court pour le titre du point du jour (briefing.headline).
        fact = {"market": market, "name": name or market, "day": day}
        if relative:
            fact["change"] = trend(round(change, 1))
        else:
            word = "hausse" if change > 0 else "baisse"
            fact["change"] = f"{word} de {abs(change):.1f} {unit}".replace(".", ",")
        fact["vs_usual"] = f"{multiple:.1f} fois la variation quotidienne habituelle".replace(
            ".", ","
        )
        fact["multiple"] = round(multiple, 1)
        moves.append((multiple, fact))

    for zone in settings.power_zones:
        days = daily_power_range(zone, today - timedelta(days=366), today)
        if days and days[-1]["day"] == today.isoformat():
            label = {"FR": "France", "DE": "Allemagne"}.get(zone, zone)
            add(f"Électricité {label} (prix day-ahead moyen du jour)", days[-1]["day"],
                [d["avg"] for d in days], relative=False, unit="€/MWh",
                name=f"Électricité en {label}")  # fmt: skip
    btc = bitcoin_daily("EUR", 366)
    if btc:
        add("Bitcoin (cours quotidien en euros)", btc[-1][0], [p for _, p in btc], relative=True,
            name="Bitcoin")  # fmt: skip
    if settings.publish_etf:
        from energy_briefing.sources.yahoo_etf import ETFS, GOLD

        gold = _closes("commodity_prices", GOLD)
        if gold:
            add("Or (once troy)", gold[-1][0].isoformat(), [c for _, c in gold], relative=True,
                name="Or")  # fmt: skip
        for symbol, name, _ in ETFS:
            series = _closes("etf_prices", symbol)
            if series:
                add(f"ETF {name} ({symbol})", series[-1][0].isoformat(),
                    [c for _, c in series], relative=True, name=name)  # fmt: skip
    moves.sort(key=lambda m: m[0], reverse=True)
    return [fact for _, fact in moves[:limit]]


def _optional(compute, label: str) -> dict:
    """Bloc facultatif du point du jour (bitcoin, ETF) : une table absente ou une base qui
    échoue sur ce bloc ne doit pas priver le site et le point du jour de tout le reste."""
    try:
        return compute()
    except psycopg.Error as exc:
        log.warning("%s indisponible : %s", label, exc)
        return {}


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
            {k: v for k, v in story.items() if k not in ("articles", "summary")}
            for story in top_stories()
        ],
        "news": recent_news(),
        "bitcoin": _optional(bitcoin_facts, "bitcoin"),
        "agriculture": _optional(lambda: cereal_brief_facts(today), "agriculture"),
        # ETF : source non redistribuable, seulement si PUBLISH_ETF=true.
        "etf": _optional(etf_facts, "ETF") if settings.publish_etf else {},
        # Or : même source et même réglage que les ETF.
        "gold": _optional(gold_facts, "or") if settings.publish_etf else {},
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


# --- Bitcoin ---------------------------------------------------------------------------------
# Deux sources : le flux en direct des plateformes (stream.py, tables crypto_trades/quotes et
# leurs vues d'une minute) et le cours quotidien de CoinGecko (crypto_daily), qui sert
# d'historique et de repli quand le flux est arrêté.

VENUE_NAMES = {"kraken": "Kraken", "coinbase": "Coinbase", "bitstamp": "Bitstamp"}
CRYPTO_PAIRS = ("BTC-EUR", "BTC-USD")
LIVE_MAX_AGE_MIN = 10  # au-delà, le flux est jugé arrêté : on revient au cours quotidien
STEPS = ("1m", "5m", "15m", "1h")  # pas autorisés (insérés tels quels dans SAMPLE BY)


def _paris_minute(ts: datetime) -> str:
    """« 2026-12-14 15:05 », heure de Paris : trié dans l'ordre chronologique."""
    return ts.replace(tzinfo=UTC).astimezone(PARIS).strftime("%Y-%m-%d %H:%M")


def _vwap_by_pair(since_min: int, until_min: int = 0) -> dict[str, float]:
    """Prix moyen pondéré par les volumes, toutes plateformes, entre deux instants passés
    (en minutes avant maintenant). Plus robuste que le dernier prix d'une seule plateforme."""
    rows = db.query(
        "SELECT pair, sum(notional) / sum(volume) vwap FROM crypto_trades_1m "
        "WHERE ts >= dateadd('m', %s, now()) AND ts < dateadd('m', %s, now()) GROUP BY pair",
        (-since_min, -until_min),
    )
    return {r["pair"]: r["vwap"] for r in rows if r["vwap"] is not None}


def bitcoin_live() -> dict:
    """État du flux en direct : derniers prix par plateforme, activité et écarts sur 24 h."""
    last = db.query(
        "SELECT ts, venue, pair, price FROM crypto_trades LATEST ON ts PARTITION BY venue, pair"
    )
    if not last:
        return {}
    newest = max(r["ts"] for r in last)
    age_min = (datetime.now(UTC).replace(tzinfo=None) - newest).total_seconds() / 60
    now_vwap, ago_vwap = _vwap_by_pair(5), _vwap_by_pair(24 * 60 + 5, 24 * 60 - 5)
    day = {
        r["pair"]: r
        for r in db.query(
            "SELECT pair, sum(volume) volume, sum(trades) trades, min(low) low, max(high) high, "
            "min(ts) first FROM crypto_trades_1m WHERE ts >= dateadd('h', -24, now()) "
            "GROUP BY pair"
        )
    }
    # Durée réellement couverte par les statistiques « 24 h » : moins de 24 h si le flux
    # tourne depuis peu (ou a été arrêté). Affichée telle quelle, jamais arrondie à 24 h.
    first = min((r["first"] for r in day.values()), default=newest)
    window_h = min(24.0, round((newest - first).total_seconds() / 3600 + 1 / 60, 1))
    spreads = {
        r["pair"]: r["spread"]
        for r in db.query(
            "SELECT pair, avg(spread_bps) spread FROM crypto_quotes_1m "
            "WHERE ts >= dateadd('h', -1, now()) GROUP BY pair"
        )
    }
    pairs = {}
    for pair in CRYPTO_PAIRS:
        venues = [r for r in last if r["pair"] == pair]
        # Écart entre plateformes : seulement celles qui ont traité dans les 5 dernières minutes.
        recent = [r["price"] for r in venues if (newest - r["ts"]).total_seconds() <= 300]
        mid = now_vwap.get(pair)
        stats = day.get(pair, {})
        pairs[pair] = {
            "price": _r(mid, 0),
            "change_24h_pct": _pct(mid, ago_vwap.get(pair)),
            "high_24h": _r(stats.get("high"), 0),
            "low_24h": _r(stats.get("low"), 0),
            "volume_24h_btc": _r(stats.get("volume"), 1),
            "trades_24h": stats.get("trades"),
            "spread_bps": _r(spreads.get(pair), 2),
            "gap_between_venues": _r(max(recent) - min(recent), 0) if len(recent) > 1 else None,
            "venues": {
                VENUE_NAMES.get(r["venue"], r["venue"]): {
                    "price": _r(r["price"], 0),
                    "last_trade": _paris_minute(r["ts"]),
                }
                for r in venues
            },
        }
    return {
        "last_trade": _paris_minute(newest),
        "age_minutes": round(age_min, 1),
        "live": age_min <= LIVE_MAX_AGE_MIN,
        "window_hours": window_h,
        "pairs": pairs,
    }


def bitcoin_daily(currency: str = "EUR", days: int = 365) -> list[tuple[str, float]]:
    """Cours quotidien (CoinGecko, 0 h UTC ; le jour en cours : dernière valeur connue)."""
    rows = db.query(
        "SELECT ts, price FROM crypto_daily WHERE asset = 'BTC' AND currency = %s "
        "AND ts >= dateadd('d', %s, now()) ORDER BY ts",
        (currency, -days),
    )
    return [(r["ts"].date().isoformat(), round(r["price"])) for r in rows]


def bitcoin_facts() -> dict:
    """Le bitcoin pour le point du jour et l'assistant : prix et écarts déjà calculés.

    Prix et variation sur 24 h : flux en direct s'il tourne (la variation sur 24 h seulement
    s'il a 24 h d'historique), sinon dernier cours quotidien, sans variation sur 24 h.
    Variations sur 7 et 30 jours : face au cours quotidien (0 h UTC) d'il y a 7 et 30 jours.
    """
    daily = {c: bitcoin_daily(c, 40) for c in ("EUR", "USD")}
    live = bitcoin_live()
    if not daily["EUR"] and not live:
        return {}
    facts: dict = {"asset": "bitcoin (BTC)"}
    for currency, pair in (("EUR", "BTC-EUR"), ("USD", "BTC-USD")):
        series = daily[currency]
        stream = live.get("pairs", {}).get(pair, {}) if live.get("live") else {}
        price = stream.get("price") or (series[-1][1] if series else None)
        by_day = dict(series)
        ref = series[-1][0] if series else None

        def before(days: int, by_day=by_day, ref=ref):
            if not ref:
                return None
            return by_day.get((date.fromisoformat(ref) - timedelta(days=days)).isoformat())

        key = currency.lower()
        facts[f"price_{key}"] = price
        facts[f"change_24h_{key}_pct"] = stream.get("change_24h_pct")
        facts[f"change_7d_{key}_pct"] = _pct(price, before(7))
        facts[f"change_30d_{key}_pct"] = _pct(price, before(30))
    # Statistiques sur 24 h : seulement si le flux couvre vraiment la journée écoulée.
    if live.get("live") and live["window_hours"] >= 23.5:
        eur = live["pairs"]["BTC-EUR"]
        facts["high_24h_eur"], facts["low_24h_eur"] = eur["high_24h"], eur["low_24h"]
        pairs = live["pairs"].values()
        facts["volume_24h_btc"] = _r(sum(p["volume_24h_btc"] or 0 for p in pairs), 1)
        facts["trades_24h"] = sum(p["trades_24h"] or 0 for p in pairs)
    facts["live"] = bool(live.get("live"))  # flux en direct actif (sinon : cours quotidien)
    if live.get("live"):
        facts["source"] = "transactions en direct de Kraken, Coinbase et Bitstamp ; CoinGecko"
        facts["as_of"] = live["last_trade"]
    else:
        facts["source"] = "CoinGecko (cours quotidien)"
        facts["as_of"] = daily["EUR"][-1][0] if daily["EUR"] else None
    # Le modèle lit mal null : une variation absente n'est pas transmise.
    return {k: v for k, v in facts.items() if v is not None}


def bitcoin_intraday(pair: str = "BTC-EUR", hours: int = 24, step: str = "5m") -> dict:
    """Prix moyen pondéré par plateforme, au pas `step`, sur les `hours` dernières heures."""
    if step not in STEPS:
        raise ValueError(f"pas inconnu : {step}")
    rows = db.query(
        "SELECT ts, venue, sum(notional) / sum(volume) vwap FROM crypto_trades_1m "
        f"WHERE pair = %s AND ts >= dateadd('h', %s, now()) SAMPLE BY {step} ORDER BY ts",
        (pair, -hours),
    )
    series: dict[str, list] = {}
    for r in rows:
        if r["vwap"] is not None:
            name = VENUE_NAMES.get(r["venue"], r["venue"])
            series.setdefault(name, []).append([_paris_minute(r["ts"]), round(r["vwap"], 1)])
    return series


def bitcoin_activity(hours: int = 48) -> dict:
    """Messages reçus par heure : transactions par plateforme, mises à jour du carnet Kraken."""
    trades = db.query(
        "SELECT ts, venue, sum(trades) n FROM crypto_trades_1m "
        "WHERE ts >= dateadd('h', %s, now()) SAMPLE BY 1h ORDER BY ts",
        (-hours,),
    )
    quotes = db.query(
        "SELECT ts, sum(updates) n FROM crypto_quotes_1m "
        "WHERE ts >= dateadd('h', %s, now()) SAMPLE BY 1h ORDER BY ts",
        (-hours,),
    )
    result: dict[str, list] = {}
    for r in trades:
        name = VENUE_NAMES.get(r["venue"], r["venue"])
        result.setdefault(name, []).append([_paris_minute(r["ts"]), r["n"]])
    return {
        "trades": result,
        "quotes": [[_paris_minute(r["ts"]), r["n"]] for r in quotes],
    }


# --- ETF -------------------------------------------------------------------------------------


def _close_on_or_before(series: list[tuple[date, float]], target: date) -> float | None:
    """Dernière clôture connue à la date cible (week-ends et jours fériés : la veille)."""
    value = None
    for day, close in series:
        if day > target:
            break
        value = close
    return value


def etf_facts() -> dict:
    """Dernière clôture de chaque ETF et ses variations (1 jour, 1 mois, depuis le 1er janvier,
    1 an), plus la plus forte hausse et la plus forte baisse de la séance : rien à calculer."""
    from energy_briefing.sources.yahoo_etf import ETFS, FAMILIES

    rows = db.query(
        "SELECT ts, symbol, close, currency FROM etf_prices "
        "WHERE ts >= dateadd('d', -400, now()) ORDER BY ts"
    )
    by_symbol: dict[str, list] = {}
    currency: dict[str, str] = {}
    for r in rows:
        by_symbol.setdefault(r["symbol"], []).append((r["ts"].date(), r["close"]))
        currency[r["symbol"]] = r["currency"]
    items = []
    for symbol, name, family in ETFS:
        series = by_symbol.get(symbol)
        if not series:
            continue
        last_day, last = series[-1]
        prev = series[-2][1] if len(series) > 1 else None
        year_end = _close_on_or_before(series, date(last_day.year - 1, 12, 31))
        items.append(
            {
                "symbol": symbol,
                "name": name,
                "family": FAMILIES[family],
                "currency": currency[symbol],
                "last_session": last_day.isoformat(),
                "close": _r(last, 2),
                "change_1d_pct": _pct(last, prev),
                "change_1m_pct": _pct(last, _close_on_or_before(series, last_day - timedelta(30))),
                "change_ytd_pct": _pct(last, year_end),
                "change_1y_pct": _pct(last, _close_on_or_before(series, last_day - timedelta(365))),
            }
        )
    if not items:
        return {}
    moved = [i for i in items if i["change_1d_pct"] is not None]
    pick = lambda i: {k: i[k] for k in ("symbol", "name", "change_1d_pct")}  # noqa: E731
    # « Plus haute » et « plus basse » variation, et non « hausse » et « baisse » : un jour où
    # tout monte, la plus basse variation reste une hausse.
    return {
        "source": "Yahoo Finance, cours de clôture (indicatif), dans la devise de cotation",
        "etfs": items,
        "highest_1d": pick(max(moved, key=lambda i: i["change_1d_pct"])) if moved else None,
        "lowest_1d": pick(min(moved, key=lambda i: i["change_1d_pct"])) if moved else None,
    }


def etf_history(days: int = 365) -> dict:
    """Performance comparée sur la période : chaque ETF en base 100 au début de la fenêtre
    (ou à sa première cotation, pour un ETF plus jeune). Calculé ici, pas dans le navigateur.
    Seulement les ETF suivis : ceux retirés de la liste restent en base, sans être affichés."""
    from energy_briefing.sources.yahoo_etf import ETFS

    followed = {symbol for symbol, _, _ in ETFS}
    rows = db.query(
        "SELECT ts, symbol, close FROM etf_prices WHERE ts >= dateadd('d', %s, now()) ORDER BY ts",
        (-days,),
    )
    series: dict[str, list] = {}
    base: dict[str, float] = {}
    for r in rows:
        if r["symbol"] not in followed:
            continue
        first = base.setdefault(r["symbol"], r["close"])
        series.setdefault(r["symbol"], []).append(
            [r["ts"].date().isoformat(), round(r["close"] / first * 100, 2)]
        )
    return series
