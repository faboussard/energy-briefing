"""Actualités énergie via des flux RSS publics.

On ne stocke que le titre, le lien et le chapô (résumé du flux), jamais l'article complet :
le point du jour cite et renvoie vers la source. Sources françaises et internationales, aux
flux gratuits : médias spécialisés, et grands médias généralistes filtrés sur l'énergie.
"""

import calendar
import html
import re
from datetime import UTC, datetime

import feedparser
import httpx

from energy_briefing.sources import http
from energy_briefing.stories import is_energy

# Sources gratuites : le flux RSS (titre, chapô, lien) est en accès libre. Certains grands
# médias réservent une partie de leurs articles aux abonnés : on n'en garde que le titre et le
# chapô publics, avec le lien. Ils servent surtout à mesurer le « bruit » d'un sujet
# (stories.py) : une annonce majeure est reprise par tous.
# (nom, langue, URL du flux, filtre énergie) : filtre=True pour les flux généralistes, dont on
# ne garde que les articles qui parlent d'énergie (stories.is_energy).
FEEDS = [
    # Médias spécialisés énergie
    ("Connaissance des Énergies", "fr", "https://www.connaissancedesenergies.org/rss.xml", False),
    ("Révolution Énergétique", "fr", "https://www.revolution-energetique.com/feed/", False),
    ("L'EnerGeek", "fr", "https://lenergeek.com/feed/", False),
    ("Le Monde – Énergies", "fr", "https://www.lemonde.fr/energies/rss_full.xml", False),
    ("Clean Energy Wire", "en", "https://www.cleanenergywire.org/rss.xml", False),
    ("Energy Monitor", "en", "https://www.energymonitor.ai/feed/", False),
    ("LNG Prime", "en", "https://lngprime.com/feed/", False),
    ("OilPrice.com", "en", "https://oilprice.com/rss/main", True),  # mêle marchés et énergie
    ("World Nuclear News", "en", "https://www.world-nuclear-news.org/rss", False),
    ("The Guardian – Energy", "en", "https://www.theguardian.com/environment/energy/rss", False),
    # Grands médias généralistes : filtrés sur l'énergie
    ("Le Figaro", "fr", "https://www.lefigaro.fr/rss/figaro_economie.xml", True),
    ("Le Parisien", "fr", "https://feeds.leparisien.fr/leparisien/rss/economie", True),
    ("franceinfo", "fr", "https://www.franceinfo.fr/economie.rss", True),
    ("BFM", "fr", "https://www.bfmtv.com/rss/economie/", True),
    (
        "Libération",
        "fr",
        "https://www.liberation.fr/arc/outboundfeeds/rss-all/?outputType=xml",
        True,
    ),
    ("L'Express", "fr", "https://www.lexpress.fr/arc/outboundfeeds/rss/economie.xml", True),
    ("20 Minutes", "fr", "https://www.20minutes.fr/feeds/rss-planete.xml", True),
    ("Reporterre", "fr", "https://reporterre.net/spip.php?page=backend", True),
]
# Fil d'actualité du site : médias spécialisés seulement. Les grands médias généralistes
# publient beaucoup, et leurs articles filtrés par mots-clés restent parfois hors sujet : ils
# servent au classement des sujets (stories.py) et à la recherche de l'assistant.
SPECIALIZED = tuple(name for name, _, _, general in FEEDS if not general)

SOURCE = "rss"  # nom de la source dans le journal ingest_runs
# On se présente honnêtement comme un lecteur RSS. Depuis une adresse de datacenter (VPS),
# certains sites protégés (Cloudflare, DataDome) refusent quand même (403) : on ne contourne
# pas leur protection, on retire ces flux en production avec NEWS_SKIP_FEEDS.
HEADERS = {
    "User-Agent": "PointMarche/1.0 (lecteur RSS)",
    "Accept": "application/rss+xml, application/atom+xml, application/xml;q=0.9, "
    "text/xml;q=0.8, */*;q=0.5",
}
MAX_PER_FEED = 25  # certains flux renvoient des centaines d'articles
MAX_SUMMARY = 600


def _clean(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


# Phrase ajoutée par WordPress à la fin des chapôs : « L'article <titre> est apparu en premier
# sur <site>. » (en anglais : « The post <titre> appeared first on <site>. »).
BOILERPLATE = re.compile(
    r"\s*(?:L[’']article|The post)\b.{0,400}?"
    r"\b(?:est apparu en premier sur|appeared first on)\b.*$",
    re.IGNORECASE,
)


def strip_boilerplate(summary: str) -> str:
    return BOILERPLATE.sub("", summary or "").strip()


def parse(
    content: bytes | str, source: str, lang: str = "fr", energy_only: bool = False
) -> list[dict]:
    feed = feedparser.parse(content)
    rows = []
    for entry in feed.entries:
        if len(rows) >= MAX_PER_FEED:
            break
        published = entry.get("published_parsed") or entry.get("updated_parsed")
        if not published or not entry.get("link"):
            continue
        if energy_only and not is_energy(f"{entry.get('title', '')} {entry.get('summary', '')}"):
            continue
        rows.append(
            {
                "ts": datetime.fromtimestamp(calendar.timegm(published), UTC),
                "source": source,
                "lang": lang,
                "title": _clean(entry.get("title", "")),
                "link": entry["link"],
                "summary": strip_boilerplate(_clean(entry.get("summary", "")))[:MAX_SUMMARY],
            }
        )
    return rows


def fetch(
    feeds: list[tuple[str, str, str, bool]] = FEEDS, skip: tuple[str, ...] = ()
) -> tuple[list[dict], list[str]]:
    """Renvoie (articles, erreurs) : un flux en panne ne bloque pas les autres.

    skip : noms de flux à ignorer (ceux qui refusent l'adresse du serveur).
    """
    rows, errors = [], []
    for source, lang, url, energy_only in feeds:
        if source in skip:
            continue
        try:
            # 2 essais seulement : un flux en panne ne doit pas retarder les autres.
            response = http.get(url, headers=HEADERS, timeout=30, attempts=2)
            response.raise_for_status()
            rows.extend(parse(response.content, source, lang, energy_only))
        except httpx.HTTPError as exc:
            errors.append(f"{source} : {exc}")
    return rows, errors
