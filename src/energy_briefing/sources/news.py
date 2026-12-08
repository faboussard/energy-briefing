"""Actualités énergie via des flux RSS publics.

On ne stocke que le titre, le lien et le chapô (résumé du flux), jamais l'article complet :
le point du jour cite et renvoie vers la source. Sources françaises et internationales,
toutes gratuites et sans abonnement.
"""

import calendar
import html
import re
from datetime import UTC, datetime

import feedparser
import httpx

from energy_briefing.sources import http

# Uniquement des sources gratuites, en accès libre (pas de paywall).
# (nom, langue, URL du flux)
FEEDS = [
    ("Connaissance des Énergies", "fr", "https://www.connaissancedesenergies.org/rss.xml"),
    ("Révolution Énergétique", "fr", "https://www.revolution-energetique.com/feed/"),
    ("L'EnerGeek", "fr", "https://lenergeek.com/feed/"),
    ("Clean Energy Wire", "en", "https://www.cleanenergywire.org/rss.xml"),
    ("Energy Monitor", "en", "https://www.energymonitor.ai/feed/"),
    ("LNG Prime", "en", "https://www.lngprime.com/feed/"),
    ("OilPrice.com", "en", "https://oilprice.com/rss/main"),
    ("World Nuclear News", "en", "https://www.world-nuclear-news.org/rss"),
    ("The Guardian – Energy", "en", "https://www.theguardian.com/environment/energy/rss"),
]
SOURCE = "rss"  # nom de la source dans le journal ingest_runs
MAX_PER_FEED = 25  # certains flux renvoient des centaines d'articles
MAX_SUMMARY = 600


def _clean(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def parse(content: bytes | str, source: str, lang: str = "fr") -> list[dict]:
    feed = feedparser.parse(content)
    rows = []
    for entry in feed.entries[:MAX_PER_FEED]:
        published = entry.get("published_parsed") or entry.get("updated_parsed")
        if not published or not entry.get("link"):
            continue
        rows.append(
            {
                "ts": datetime.fromtimestamp(calendar.timegm(published), UTC),
                "source": source,
                "lang": lang,
                "title": _clean(entry.get("title", "")),
                "link": entry["link"],
                "summary": _clean(entry.get("summary", ""))[:MAX_SUMMARY],
            }
        )
    return rows


def fetch(feeds: list[tuple[str, str, str]] = FEEDS) -> tuple[list[dict], list[str]]:
    """Renvoie (articles, erreurs) : un flux en panne ne bloque pas les autres."""
    rows, errors = [], []
    for source, lang, url in feeds:
        try:
            # 2 essais seulement : un flux en panne ne doit pas retarder les autres.
            response = http.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=30, attempts=2)
            response.raise_for_status()
            rows.extend(parse(response.content, source, lang))
        except httpx.HTTPError as exc:
            errors.append(f"{source} : {exc}")
    return rows, errors
