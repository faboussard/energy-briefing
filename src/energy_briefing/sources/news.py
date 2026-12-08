"""Actualités énergie via des flux RSS publics.

On ne stocke que le titre, le lien et le chapô (résumé du flux), jamais l'article complet :
le point du jour cite et renvoie vers la source.
"""

import calendar
import html
import re
from datetime import UTC, datetime

import feedparser
import httpx

FEEDS = {
    "Le Monde – Énergies": "https://www.lemonde.fr/energies/rss_full.xml",
    "Connaissance des Énergies": "https://www.connaissancedesenergies.org/rss.xml",
    "Google Actualités": (
        "https://news.google.com/rss/search?"
        "q=prix+(%C3%A9lectricit%C3%A9+OR+gaz)+march%C3%A9+when:3d&hl=fr&gl=FR&ceid=FR:fr"
    ),
}
MAX_SUMMARY = 600


def _clean(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def parse(content: bytes | str, source: str) -> list[dict]:
    feed = feedparser.parse(content)
    rows = []
    for entry in feed.entries:
        published = entry.get("published_parsed") or entry.get("updated_parsed")
        if not published or not entry.get("link"):
            continue
        rows.append(
            {
                "ts": datetime.fromtimestamp(calendar.timegm(published), UTC),
                "source": source,
                "title": _clean(entry.get("title", "")),
                "link": entry["link"],
                "summary": _clean(entry.get("summary", ""))[:MAX_SUMMARY],
            }
        )
    return rows


def fetch(feeds: dict[str, str] = FEEDS) -> tuple[list[dict], list[str]]:
    """Renvoie (articles, erreurs) : un flux en panne ne bloque pas les autres."""
    rows, errors = [], []
    for source, url in feeds.items():
        try:
            response = httpx.get(
                url, headers={"User-Agent": "Mozilla/5.0"}, timeout=30, follow_redirects=True
            )
            response.raise_for_status()
            rows.extend(parse(response.content, source))
        except httpx.HTTPError as exc:
            errors.append(f"{source} : {exc}")
    return rows, errors
