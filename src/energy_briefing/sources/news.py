"""Actualités (énergie, bitcoin, or, bourse et ETF) via des flux RSS publics.

On ne stocke que le titre, le lien et le chapô (résumé du flux), jamais l'article complet :
le point du jour cite et renvoie vers la source. Sources françaises et internationales, aux
flux gratuits : médias spécialisés, et grands médias généralistes filtrés sur les rubriques du
site (stories.THEMES).
"""

import calendar
import html
import re
from datetime import UTC, datetime
from typing import NamedTuple

import feedparser
import httpx

from energy_briefing.sources import http
from energy_briefing.stories import is_topical

# Sources gratuites : le flux RSS (titre, chapô, lien) est en accès libre. Certains grands
# médias réservent une partie de leurs articles aux abonnés : on n'en garde que le titre et le
# chapô publics, avec le lien. Ils servent surtout à mesurer le « bruit » d'un sujet
# (stories.py) : une annonce majeure est reprise par tous.


class Feed(NamedTuple):
    name: str  # nom du média : deux flux d'un même média portent le même nom
    lang: str
    url: str
    # Ne garder que les articles qui relèvent d'une rubrique du site (stories.is_topical) :
    # flux généralistes, ou flux financiers qui parlent aussi de résultats d'entreprises.
    filtered: bool
    # Média spécialisé : un sujet qu'il est seul à traiter compte quand même. Les grands
    # médias généralistes, filtrés par mots-clés, publient parfois des articles hors sujet.
    specialized: bool


FEEDS = [
    # Énergie : médias spécialisés
    Feed("Connaissance des Énergies", "fr", "https://www.connaissancedesenergies.org/rss.xml", False, True),  # noqa: E501
    Feed("Révolution Énergétique", "fr", "https://www.revolution-energetique.com/feed/", False, True),  # noqa: E501
    Feed("L'EnerGeek", "fr", "https://lenergeek.com/feed/", False, True),
    Feed("Le Monde – Énergies", "fr", "https://www.lemonde.fr/energies/rss_full.xml", False, True),
    Feed("Clean Energy Wire", "en", "https://www.cleanenergywire.org/rss.xml", False, True),
    Feed("Energy Monitor", "en", "https://www.energymonitor.ai/feed/", False, True),
    Feed("LNG Prime", "en", "https://lngprime.com/feed/", False, True),
    Feed("OilPrice.com", "en", "https://oilprice.com/rss/main", True, False),  # noqa: E501 - mêle marchés et énergie
    Feed("World Nuclear News", "en", "https://www.world-nuclear-news.org/rss", False, True),
    Feed("The Guardian – Energy", "en", "https://www.theguardian.com/environment/energy/rss", False, True),  # noqa: E501
    # Agriculture : flux généraliste filtré sur les sujets agricoles du site.
    Feed("Terre-net", "fr", "https://www.terre-net.fr/rss/", True, True),
    # Bitcoin et cryptos : médias spécialisés
    Feed("Journal du Coin", "fr", "https://journalducoin.com/feed/", False, True),
    Feed("Cryptoast", "fr", "https://cryptoast.fr/feed/", False, True),
    Feed("CoinDesk", "en", "https://www.coindesk.com/arc/outboundfeeds/rss/", False, True),
    Feed("Decrypt", "en", "https://decrypt.co/feed", False, True),
    # Marchés (or, bourse, ETF) : médias financiers, filtrés sur les rubriques
    Feed("Investing.com France", "fr", "https://fr.investing.com/rss/news_25.rss", True, True),  # noqa: E501 - actions
    Feed("Investing.com France", "fr", "https://fr.investing.com/rss/news_11.rss", True, True),  # noqa: E501 - matières premières
    Feed("CNBC", "en", "https://www.cnbc.com/id/10000664/device/rss/rss.html", True, True),
    Feed("MarketWatch", "en", "https://feeds.content.dowjones.io/public/rss/mw_marketpulse", True, True),  # noqa: E501
    # Grands médias généralistes : filtrés sur les rubriques
    Feed("Le Figaro", "fr", "https://www.lefigaro.fr/rss/figaro_economie.xml", True, False),
    Feed("Le Parisien", "fr", "https://feeds.leparisien.fr/leparisien/rss/economie", True, False),
    Feed("franceinfo", "fr", "https://www.franceinfo.fr/economie.rss", True, False),
    Feed("BFM", "fr", "https://www.bfmtv.com/rss/economie/", True, False),
    Feed("BFM", "fr", "https://www.bfmtv.com/rss/crypto/", True, False),
    Feed("Libération", "fr", "https://www.liberation.fr/arc/outboundfeeds/rss-all/?outputType=xml", True, False),  # noqa: E501
    Feed("L'Express", "fr", "https://www.lexpress.fr/arc/outboundfeeds/rss/economie.xml", True, False),  # noqa: E501
    Feed("20 Minutes", "fr", "https://www.20minutes.fr/feeds/rss-planete.xml", True, False),
    Feed("Reporterre", "fr", "https://reporterre.net/spip.php?page=backend", True, False),
]  # fmt: skip
# Fil d'actualité du site et sujets d'un seul média : médias spécialisés seulement.
SPECIALIZED = tuple(dict.fromkeys(f.name for f in FEEDS if f.specialized))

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
    content: bytes | str, source: str, lang: str = "fr", filtered: bool = False
) -> list[dict]:
    feed = feedparser.parse(content)
    rows = []
    for entry in feed.entries:
        if len(rows) >= MAX_PER_FEED:
            break
        published = entry.get("published_parsed") or entry.get("updated_parsed")
        if not published or not entry.get("link"):
            continue
        if filtered and not is_topical(f"{entry.get('title', '')} {entry.get('summary', '')}"):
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


def fetch(feeds: list[Feed] = FEEDS, skip: tuple[str, ...] = ()) -> tuple[list[dict], list[str]]:
    """Renvoie (articles, erreurs) : un flux en panne ne bloque pas les autres.

    skip : noms de flux à ignorer (ceux qui refusent l'adresse du serveur).
    """
    rows, errors = [], []
    for source, lang, url, filtered, _ in feeds:
        if source in skip:
            continue
        try:
            # 2 essais seulement : un flux en panne ne doit pas retarder les autres.
            response = http.get(url, headers=HEADERS, timeout=30, attempts=2)
            response.raise_for_status()
            rows.extend(parse(response.content, source, lang, filtered))
        except httpx.HTTPError as exc:
            errors.append(f"{source} : {exc}")
    return rows, errors
