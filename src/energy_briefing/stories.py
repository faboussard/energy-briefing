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

# Repérage des articles qui parlent d'énergie, pour les flux généralistes. Comparaison sans
# accents. Racines (début de mot) et mots entiers (sigles courts, mots ambigus).
ENERGY_PREFIXES = (
    "energ", "electri", "gazier", "gaziere", "nucleai", "nuclear", "reacteur", "reactor",
    "petrol", "carburant", "eolien", "eolienne", "solaire", "photovolt", "renouvel", "renewabl",
    "hydrogen", "hydroelectr", "charbon", "uranium", "batteri", "fioul", "chauffag", "raffin",
    "refiner", "gazoduc", "oleoduc", "pipeline",
)  # fmt: skip
ENERGY_WORDS = {
    "gaz", "gas", "epr", "epr2", "smr", "smrs", "gnl", "lng", "oil", "wind", "solar", "coal",
    "carbon", "carbone", "co2", "opep", "opec", "brent", "baril", "barils", "barrel", "barrels",
    "edf", "engie", "totalenergies", "rte", "enedis", "grdf", "power", "grid", "centrale",
    "centrales", "barrage", "barrages", "diesel", "gazole", "kwh", "mwh", "twh", "gw", "mw",
}  # fmt: skip


def fold(text: str) -> str:
    """Minuscules sans accents : « Réacteur » -> « reacteur »."""
    decomposed = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in decomposed if not unicodedata.combining(c)).lower()


def words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", fold(text))


def is_energy(text: str) -> bool:
    return any(w in ENERGY_WORDS or w.startswith(ENERGY_PREFIXES) for w in words(text))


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


def top_stories(articles: list[dict], limit: int = 6, min_sources: int = 2) -> list[dict]:
    """Sujets repris par au moins `min_sources` médias, du plus repris au moins repris.

    articles : {"ts": datetime, "source", "lang", "title", "link"}, du plus récent au plus ancien.
    """
    stories = []
    for group in cluster(articles):
        members = [articles[i] for i in group]
        sources = sorted({a["source"] for a in members})
        if len(sources) < min_sources:
            continue
        # Titre affiché : un article en français si possible, le plus ancien (souvent le
        # titre d'origine de l'annonce).
        french = [a for a in members if a["lang"] == "fr"] or members
        lead = min(french, key=lambda a: a["ts"])
        stories.append(
            {
                "title": lead["title"],
                "link": lead["link"],
                "source": lead["source"],
                "media_count": len(sources),
                "sources": sources,
                "first": min(a["ts"] for a in members),
                "last": max(a["ts"] for a in members),
                "articles": [
                    {"source": a["source"], "title": a["title"], "link": a["link"]}
                    for a in members[:8]
                ],
            }
        )
    stories.sort(key=lambda s: (s["media_count"], len(s["articles"]), s["last"]), reverse=True)
    return stories[:limit]
