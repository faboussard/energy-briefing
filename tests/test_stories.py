"""Regroupement des titres par sujet, rubriques et filtre des flux généralistes."""

from datetime import datetime, timedelta

from energy_briefing.sources import news
from energy_briefing.stories import by_theme, cluster, is_topical, stems, theme, top_stories

T0 = datetime(2026, 12, 3, 8)


def article(source: str, title: str, hours: int = 0, lang: str = "fr") -> dict:
    return {
        "ts": T0 + timedelta(hours=hours),
        "source": source,
        "lang": lang,
        "title": title,
        "link": f"https://example.org/{source}/{hours}",
    }


ARTICLES = [
    article("Le Monde", "Emmanuel Macron annonce huit réacteurs EPR2 supplémentaires", 5),
    article("Le Figaro", "Nucléaire : Macron officialise huit nouveaux réacteurs EPR2", 3),
    article(
        "Révolution Énergétique", "Macron s'apprête à officialiser la construction de 8 EPR2", 0
    ),
    article("World Nuclear News", "Macron confirms eight more EPR2 reactors", 6, "en"),
    article("LNG Prime", "Qatar ships first LNG cargo from new train", 1, "en"),
    article("Le Parisien", "Prix de l'électricité : ce qui change au 1er février", 2),
    article("BFM", "Prix de l'électricité : ce qui change au 1er février pour les ménages", 4),
    article("Le Parisien", "Carburants : le prix du gazole baisse encore", 7),
]


def test_stems_ignore_accents_stopwords_and_plural():
    assert stems("Les réacteurs nucléaires") == stems("le réacteur nucléaire")
    assert "nuclea" in stems("nuclear") & stems("nucléaire")
    assert "les" not in stems("Les réacteurs")


def test_same_announcement_is_one_story_across_media_and_languages():
    groups = cluster(ARTICLES)
    epr = next(g for g in groups if 0 in g)
    assert sorted(epr) == [0, 1, 2, 3]
    # Un article sans rapport reste seul.
    assert [4] in groups


def test_top_stories_ranked_by_number_of_media():
    result = top_stories(ARTICLES)
    assert [s["media_count"] for s in result] == [4, 2]
    first = result[0]
    # Titre affiché : le plus ancien article en français (le titre d'origine de l'annonce).
    assert first["source"] == "Révolution Énergétique"
    assert first["sources"] == sorted(["Le Monde", "Le Figaro", "Révolution Énergétique",
                                       "World Nuclear News"])  # fmt: skip
    assert first["first"] == T0 and first["last"] == T0 + timedelta(hours=6)
    # Un sujet couvert par un seul média n'est pas du « bruit ».
    assert all("gazole" not in s["title"] for s in result)


def test_is_topical_for_general_media_feeds():
    assert is_topical("Nucléaire : huit EPR2 de plus")
    assert is_topical("Le prix du gazole baisse")
    assert is_topical("La Bourse de Paris termine en hausse")
    assert is_topical("Le bitcoin repasse les 100 000 dollars")
    assert is_topical("Le prix du blé progresse à Rouen")
    assert is_topical("Le maïs progresse en France")
    assert not is_topical("Le marché hésite, mais reste ouvert")
    assert not is_topical("Gazette des sports")  # « gaz » doit être un mot entier
    assert not is_topical("Or, le gouvernement hésite")  # « or » conjonction
    assert not is_topical("Le Ballon d'or attribué ce soir")


RSS = """<?xml version="1.0"?><rss version="2.0"><channel><title>Eco</title>
<item><title>Le Tour de France passe par Lyon</title><link>https://example.org/1</link>
<pubDate>Wed, 03 Dec 2026 08:00:00 +0100</pubDate></item>
<item><title>EDF : huit EPR2 de plus</title><link>https://example.org/2</link>
<pubDate>Wed, 03 Dec 2026 09:00:00 +0100</pubDate></item>
</channel></rss>"""


def test_general_feed_keeps_only_topical_articles():
    assert len(news.parse(RSS, "Eco", "fr")) == 2
    rows = news.parse(RSS, "Eco", "fr", filtered=True)
    assert [r["title"] for r in rows] == ["EDF : huit EPR2 de plus"]


def test_theme_of_a_title():
    assert theme("Macron annonce huit réacteurs EPR2") == "energie"
    assert theme("Qatar ships first LNG cargo") == "energie"
    assert theme("Prix de l'électricité : ce qui change au 1er février") == "energie"
    assert theme("Le bitcoin chute sous les 90 000 dollars") == "bitcoin"
    assert theme("Les ETF crypto attirent les investisseurs") == "bitcoin"  # 1-1 : le plus précis
    assert theme("Le cours de l'or bat un record") == "or"
    assert theme("Gold hits record high as dollar slips") == "or"
    assert theme("Wall Street : le S&P 500 termine en hausse") == "bourse"
    assert theme("Le CAC 40 recule à la clôture") == "bourse"
    assert theme("Le blé Euronext reprend son souffle") == "agriculture"
    assert theme("Le maïs repart à la hausse") == "agriculture"
    # Le minage consomme de l'électricité, mais le sujet est le bitcoin.
    assert theme("Le minage de bitcoin consomme autant d'électricité que la Suisse") == "bitcoin"
    assert theme("Le Conseil européen se réunit") is None
    assert theme("La Banque centrale européenne conseille de garder du liquide") is None


def test_agriculture_news_has_its_own_rubric():
    groups = by_theme(
        [dict(article("Terre-net", "Les céréales repartent à la hausse à Chicago"), summary="")],
        specialized=("Terre-net",),
    )
    assert [(group["key"], group["name"]) for group in groups] == [("agriculture", "Agriculture")]


def test_by_theme_keeps_the_biggest_stories_of_each_theme():
    articles = [dict(a, summary="") for a in ARTICLES] + [
        article("Révolution Énergétique", f"Nouveau parc éolien numéro {i} en Bretagne", i)
        for i in range(5)
    ]
    articles += [
        dict(article("Cryptoast", "Le bitcoin repasse les 100 000 dollars", 8), summary=""),
        dict(article("BFM", "Le cours de l'or bat un record", 9), summary=""),
    ]
    groups = by_theme(articles, specialized=("Révolution Énergétique", "LNG Prime", "Cryptoast"))
    names = [g["key"] for g in groups]
    # Ordre fixe des rubriques ; rubrique sans sujet absente (l'or : un seul média généraliste).
    assert names == ["energie", "bitcoin"]
    energy = groups[0]["stories"]
    assert energy[0]["media_count"] == 4 and groups[0]["name"] == "Énergie"
    assert len(energy) == 2  # deux sujets par rubrique
    # Un grand média généraliste seul (Le Parisien, gazole) ne suffit pas à faire un sujet.
    assert all("gazole" not in s["title"] for g in groups for s in g["stories"])
