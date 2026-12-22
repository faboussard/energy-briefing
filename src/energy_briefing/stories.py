"""Les sujets qui font le plus de bruit : regrouper les articles qui parlent du même événement.

Une annonce majeure (« Macron annonce huit EPR2 ») est reprise par beaucoup de médias, chacun
avec son titre. On regroupe les titres proches, puis on classe les sujets par nombre de médias
distincts : c'est la mesure du « bruit », indépendante de l'heure de publication et du volume
d'un seul site très prolifique.

Méthode, volontairement simple et explicable :
1. chaque titre devient un ensemble de racines de mots : minuscules, sans accents, sans mots
   vides, tronqués à 6 lettres (« réacteurs » et « réacteur » -> « reacte » ; « nucléaire »
   et « nuclear » -> « nuclea », ce qui rapproche aussi certains titres anglais) ;
2. deux titres sont proches si leurs racines communes pèsent assez (similarité cosinus) :
   chaque racine est pondérée par sa rareté (IDF), pour que « nucléaire » ou « prix », présents
   partout, comptent peu et « Penly » ou « EPR2 » beaucoup ;
3. un article rejoint le sujet dont il est le plus proche, ou en crée un nouveau.
Aucun modèle de langage : le classement est reproductible et vérifiable.
"""

import math
import re
import unicodedata
from collections import Counter

STEM = 6
MIN_SHARED = 2  # au moins deux racines communes : un seul mot ne suffit pas
THRESHOLD = 0.3  # similarité minimale (0 à 1) pour rejoindre un sujet

STOPWORDS = set(
    """
    le la les un une des du de d l au aux et ou en dans sur sous par pour avec sans ce cet cette
    ces son sa ses leur leurs qui que quoi dont ou est sont a ont plus moins tres pas ne se
    comme mais aussi apres avant entre vers chez contre selon fait faire veut peut doit
    nouveau nouvelle nouveaux nouvelles one
    the a an of to in on for and or with from by at as is are be its their this that new
    after over into about says say said could would will can may how why what when who
    """.split()
)


def fold(text: str) -> str:
    """Minuscules sans accents : « Réacteur » -> « reacteur »."""
    decomposed = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in decomposed if not unicodedata.combining(c)).lower()


def words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", fold(text))


# « huit EPR2 », « 8 EPR2 » et « eight EPR2 » : même nombre.
NUMBERS = {
    "deux": "2", "trois": "3", "quatre": "4", "cinq": "5", "six": "6", "sept": "7", "huit": "8",
    "neuf": "9", "dix": "10", "two": "2", "three": "3", "four": "4", "five": "5", "seven": "7",
    "eight": "8", "nine": "9", "ten": "10",
}  # fmt: skip


def stems(title: str) -> set[str]:
    result = set()
    for w in words(title):
        w = NUMBERS.get(w, w)
        if w not in STOPWORDS and (len(w) >= 3 or w.isdigit()):
            result.add(w[:STEM])
    return result


def cluster(articles: list[dict]) -> list[list[int]]:
    """Regroupe les articles ({"title": ...}) par sujet ; renvoie des listes d'indices.

    Similarité cosinus entre titres pondérés par TF-IDF (Salton et Buckley, 1988) : la mesure
    classique pour comparer des textes courts.
    """
    sets = [stems(a["title"]) for a in articles]
    df = Counter(s for st in sets for s in st)
    n = len(articles)
    # IDF lissée : jamais nulle, même pour une racine présente dans tous les titres.
    idf = {s: math.log((1 + n) / (1 + df[s])) + 1 for s in df}
    norms = [math.sqrt(sum(idf[s] ** 2 for s in st)) for st in sets]

    def similarity(i: int, j: int) -> float:
        shared = sets[i] & sets[j]
        if len(shared) < MIN_SHARED:
            return 0.0
        return sum(idf[s] ** 2 for s in shared) / (norms[i] * norms[j])

    groups: list[list[int]] = []
    for i in range(n):
        best, best_sim = None, 0.0
        for g in groups:
            sim = max(similarity(i, j) for j in g)
            if sim > best_sim:
                best, best_sim = g, sim
        if best is not None and best_sim >= THRESHOLD:
            best.append(i)
        else:
            groups.append([i])
    return groups


def _story(members: list[dict]) -> dict:
    """Un sujet à partir de ses articles (du plus récent au plus ancien)."""
    sources = sorted({a["source"] for a in members})
    # Titre affiché : un article en français si possible, le plus ancien (souvent le titre
    # d'origine de l'annonce).
    french = [a for a in members if a["lang"] == "fr"] or members
    lead = min(french, key=lambda a: a["ts"])
    return {
        "title": lead["title"],
        "link": lead["link"],
        "source": lead["source"],
        "summary": lead.get("summary") or "",
        "media_count": len(sources),
        "sources": sources,
        "first": min(a["ts"] for a in members),
        "last": max(a["ts"] for a in members),
        "articles": [
            {"source": a["source"], "title": a["title"], "link": a["link"]} for a in members[:8]
        ],
    }


def _rank(story: dict) -> tuple:
    """Du plus repris au moins repris, puis du plus récent au plus ancien."""
    return (story["media_count"], len(story["articles"]), story["last"])


def top_stories(articles: list[dict], limit: int = 6, min_sources: int = 2) -> list[dict]:
    """Sujets repris par au moins `min_sources` médias, du plus repris au moins repris.

    articles : {"ts": datetime, "source", "lang", "title", "link"}, du plus récent au plus ancien.
    """
    stories = []
    for group in cluster(articles):
        members = [articles[i] for i in group]
        if len({a["source"] for a in members}) >= min_sources:
            stories.append(_story(members))
    stories.sort(key=_rank, reverse=True)
    return stories[:limit]


# Rubriques de la page Actualités et du point du jour, dans l'ordre d'affichage :
# (clé, nom, racines, mots entiers, expressions). Comparaison sans accents. Un sujet va dans la
# rubrique dont il cite le plus de mots ; à égalité, la rubrique la plus précise (bitcoin, or,
# bourse) l'emporte sur l'énergie : « le minage de bitcoin consomme de l'électricité » parle
# d'abord du bitcoin. Expressions : expressions régulières sur le texte sans accents, pour ce
# qu'un mot seul ne suffit pas à repérer (« l'or » et non la conjonction « or », « S&P 500 »).
THEMES: list[tuple[str, str, tuple[str, ...], set[str], tuple[str, ...]]] = [
    (
        "energie", "Énergie",
        ("energ", "electricit", "gazier", "gaziere", "nucleai", "nuclear", "reacteur", "reactor",
         "atomi", "flamanvil", "uranium", "petrol", "carburant", "eolien", "solaire", "photovolt",
         "renouvel", "renewabl", "hydrogen", "hydroelectr", "biomass", "biogaz", "biomethan",
         "geotherm", "agrivolt", "charbon", "batteri", "fioul", "chauffag", "raffin", "refiner",
         "gazoduc", "oleoduc", "pipeline", "methanier", "interconnex", "delestag", "decarbon"),
        {"gaz", "gas", "epr", "epr2", "smr", "smrs", "asn", "asnr", "orano", "gnl", "lng", "oil",
         "wind", "solar", "coal", "brent", "wti", "baril", "barils", "barrel", "barrels", "opep",
         "opec", "crude", "ttf", "edf", "engie", "totalenergies", "rte", "enedis", "grdf",
         "power", "grid", "centrale", "centrales", "barrage", "barrages", "diesel", "gazole",
         "kwh", "mwh", "twh", "gw", "mw", "arenh", "blackout", "co2"},
        (),
    ),
    (
        "bitcoin", "Bitcoin et cryptos",
        ("bitcoin", "crypto", "blockchain", "ethereum", "stablecoin"),
        {"btc", "eth", "ether", "binance", "coinbase", "kraken", "bitstamp", "tether", "usdt",
         "usdc", "solana", "xrp", "halving", "satoshi", "defi", "microstrategy"},
        (),
    ),
    (
        "or", "Or et métaux précieux",
        ("lingot", "aurif"),
        {"gold", "xau", "bullion", "comex", "platine", "platinum"},
        (r"\bl['’ ]\s?or\b", r"\bmetal jaune\b", r"\bmetaux precieux\b"),
    ),
    (
        "bourse", "Bourse et ETF",
        ("boursi", "tracker"),
        {"bourse", "bourses", "etf", "etfs", "nasdaq", "msci", "stoxx", "dax", "ftse", "nikkei",
         "dow", "cac", "euronext", "equities", "sp500"},
        (r"\bs&p\b", r"\bwall street\b", r"\bstock markets?\b", r"\bmarches? actions\b"),
    ),
    (
        "agriculture", "Agriculture",
        ("agricult", "agricol", "cereal", "recolt", "moisson", "wheat", "barley",
         "maize", "harvest", "oilseed", "rapeseed", "colza", "soybean", "semenc"),
        {"ble", "orge", "grains", "grain", "corn", "crop", "crops", "soja", "usda",
         "franceagrimer"},
        (r"\bprix du ble\b",),
    ),
]  # fmt: skip
THEME_NAMES = {key: name for key, name, *_ in THEMES}


def _hits(text: str) -> list[tuple[int, str]]:
    """Nombre de mots de chaque rubrique cités dans le texte : [(nombre, clé)]."""
    tokens, folded = words(text), fold(text)
    return [
        (
            sum(w in whole or w.startswith(prefixes) for w in tokens)
            + sum(len(re.findall(p, folded)) for p in phrases)
            # Après suppression des accents, « maïs » devient la conjonction « mais ».
            + (len(re.findall(r"\bmaïs\b", text.lower())) if key == "agriculture" else 0),
            key,
        )
        for key, _, prefixes, whole, phrases in THEMES
    ]


def theme(text: str) -> str | None:
    """Clé de la rubrique d'un texte (titres, chapô), ou None s'il n'en cite aucune."""
    # À égalité : la rubrique la plus précise (tout sauf l'énergie), puis l'ordre de la liste.
    count, key = max(_hits(text), key=lambda c: (c[0], c[1] == "agriculture", c[1] != "energie"))
    return key if count else None


def is_topical(text: str) -> bool:
    """L'article relève-t-il d'une rubrique du site ? Filtre des flux généralistes."""
    return theme(text) is not None


def by_theme(
    articles: list[dict], specialized: tuple[str, ...] = (), per_theme: int = 2
) -> list[dict]:
    """Les `per_theme` plus grands sujets de chaque rubrique : [{"key", "name", "stories"}].

    Un sujet repris par un seul média n'est retenu que si ce média est spécialisé : les grands
    médias généralistes, filtrés par mots-clés, publient parfois des articles hors sujet.
    articles : avec "summary" (chapô du flux), du plus récent au plus ancien.
    """
    grouped: dict[str, list[dict]] = {}
    for group in cluster(articles):
        members = [articles[i] for i in group]
        story = _story(members)
        if story["media_count"] < 2 and story["source"] not in specialized:
            continue
        # Les titres comptent double : le chapô précise, mais peut s'éloigner du sujet.
        text = " ".join(2 * [a["title"] for a in members] + [story["summary"]])
        key = theme(text)
        if key:
            grouped.setdefault(key, []).append(story)
    result = []
    for key, name, *_ in THEMES:
        if key in grouped:
            stories = sorted(grouped[key], key=_rank, reverse=True)[:per_theme]
            result.append({"key": key, "name": name, "stories": stories})
    return result
