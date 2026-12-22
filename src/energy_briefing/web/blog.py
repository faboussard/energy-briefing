"""Blog et référencement : articles Markdown (web/blog/*.md) rendus en pages HTML côté serveur.

Pourquoi des pages à part et non une rubrique de la page unique (#blog) : Google indexe une
adresse par page. Un article doit avoir sa propre URL (/blog/<slug>), son titre, sa description
et son contenu lisibles sans JavaScript.

Format d'un article : un en-tête entre deux lignes « --- » (title, description, category,
order, date), puis le texte en Markdown, sans titre de niveau 1 (le titre vient de l'en-tête).
"""

import html
import json
import re
from dataclasses import dataclass
from datetime import date
from functools import cache
from pathlib import Path

from markdown_it import MarkdownIt

from energy_briefing.config import settings

POSTS_DIR = Path(__file__).parent / "blog"
SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
WORDS_PER_MINUTE = 220
# Rubriques du blog, dans l'ordre d'affichage : (clé, nom, rubrique du site).
CATEGORIES = [
    ("energie", "Énergie", "#energie"),
    ("bitcoin", "Bitcoin", "#bitcoin"),
    ("or", "Or", "#or"),
    ("etf", "ETF et bourse", "#etf"),
]
CATEGORY_NAMES = {key: name for key, name, _ in CATEGORIES}
SITE_NAME = "Point Marché"
SITE_DESCRIPTION = (
    "Le point quotidien des marchés : énergie en Europe, céréales en France, bitcoin en direct, "
    "or et ETF, avec un assistant qui interroge les données. Un projet de Fanny Boussard."
)
# Articles écrits par l'équipe du site : le Markdown est de confiance, mais on garde le
# préréglage sûr (HTML brut désactivé), comme pour le point du jour.
markdown = MarkdownIt("js-default").enable("table")


@dataclass(frozen=True)
class Post:
    slug: str
    title: str
    description: str
    category: str
    order: int
    published: date
    body_html: str
    minutes: int

    @property
    def url(self) -> str:
        return f"/blog/{self.slug}"


def _front_matter(text: str) -> tuple[dict, str]:
    if not text.startswith("---\n"):
        raise ValueError("en-tête --- manquant")
    head, _, body = text[4:].partition("\n---\n")
    meta = {}
    for line in head.splitlines():
        if line.strip():
            key, _, value = line.partition(":")
            meta[key.strip()] = value.strip()
    return meta, body


def parse(path: Path) -> Post:
    meta, body = _front_matter(path.read_text(encoding="utf-8"))
    slug = path.stem
    if not SLUG.match(slug):
        raise ValueError(f"{path.name} : nom de fichier invalide pour une adresse")
    if meta.get("category") not in CATEGORY_NAMES:
        raise ValueError(f"{path.name} : rubrique inconnue {meta.get('category')!r}")
    words = len(re.findall(r"\w+", body))
    return Post(
        slug=slug,
        title=meta["title"],
        description=meta["description"],
        category=meta["category"],
        order=int(meta.get("order", 9)),
        published=date.fromisoformat(meta["date"]),
        body_html=markdown.render(body),
        minutes=max(1, round(words / WORDS_PER_MINUTE)),
    )


@cache
def posts() -> tuple[Post, ...]:
    """Tous les articles, par rubrique puis dans l'ordre choisi (lus une fois au démarrage)."""
    rank = {key: i for i, (key, _, _) in enumerate(CATEGORIES)}
    found = [parse(p) for p in sorted(POSTS_DIR.glob("*.md"))]
    return tuple(sorted(found, key=lambda p: (rank[p.category], p.order, p.slug)))


def find(slug: str) -> Post | None:
    if not SLUG.match(slug):
        return None
    return next((p for p in posts() if p.slug == slug), None)


# --- Balises de référencement ----------------------------------------------------------------


def absolute(path: str) -> str:
    return settings.site_url.rstrip("/") + path


def author() -> dict:
    person = {"@type": "Person", "name": settings.author_name}
    if settings.author_links:
        person["url"] = settings.author_links[0]
        person["sameAs"] = list(settings.author_links)
    return person


def head_tags(title: str, description: str, path: str, kind: str, data: dict) -> str:
    """<title>, description, adresse canonique, aperçus (LinkedIn, X...) et données structurées
    schema.org (lues par Google pour afficher l'auteur, la date, le type de page)."""
    e = html.escape
    url = absolute(path)
    tags = [
        f"<title>{e(title)}</title>",
        f'<meta name="description" content="{e(description)}">',
        f'<meta name="author" content="{e(settings.author_name)}">',
        f'<link rel="canonical" href="{e(url)}">',
        f'<meta property="og:site_name" content="{SITE_NAME}">',
        f'<meta property="og:type" content="{kind}">',
        f'<meta property="og:title" content="{e(title)}">',
        f'<meta property="og:description" content="{e(description)}">',
        f'<meta property="og:url" content="{e(url)}">',
        f'<meta property="og:image" content="{e(absolute("/img/og.png"))}">',
        '<meta property="og:locale" content="fr_FR">',
        '<meta name="twitter:card" content="summary_large_image">',
    ]
    if settings.google_site_verification:
        tags.append(
            '<meta name="google-site-verification" '
            f'content="{e(settings.google_site_verification)}">'
        )
    # « </ » échappé : le JSON ne peut pas fermer la balise <script> qui le contient.
    payload = json.dumps({"@context": "https://schema.org", **data}, ensure_ascii=False)
    payload = payload.replace("</", "<\\/")
    tags.append(f'<script type="application/ld+json">{payload}</script>')
    return "\n".join(tags)


def home_head() -> str:
    """Balises de la page d'accueil (index.html, à la place de <!--SEO-->)."""
    return head_tags(
        f"{SITE_NAME} · électricité, gaz, bitcoin, or : le point quotidien des marchés",
        SITE_DESCRIPTION,
        "/",
        "website",
        {
            "@type": "WebSite",
            "name": SITE_NAME,
            "url": absolute("/"),
            "inLanguage": "fr-FR",
            "description": SITE_DESCRIPTION,
            "author": author(),
        },
    )


# --- Pages -----------------------------------------------------------------------------------

STYLE = """
@font-face { font-family: "Open Sans"; font-weight: 300 800; font-display: swap;
  src: url("/fonts/open-sans.woff2") format("woff2"); }
:root { --bg: #f4f5f7; --surface: #fff; --muted: #f1f2f5; --border: #e4e5ea; --ink: #2f3142;
  --ink-2: #555869; --ink-3: #868999; --brand: #1e0b5e; --brand-2: #3a1d96; --accent: #2ea3dc;
  --accent-ink: #13739f; --cta: #ffe100; --sans: "Open Sans", system-ui, sans-serif;
  --text: "Helvetica Neue", Helvetica, Arial, sans-serif; }
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--ink); font: 15px/1.55 var(--sans);
  -webkit-font-smoothing: antialiased; }
a { color: inherit; }
:focus-visible { outline: 2px solid #2a78d6; outline-offset: 2px; }
.wrap { max-width: 1200px; margin: 0 auto; padding: 0 16px; }
.masthead { background: var(--brand); color: #fff; }
.masthead .wrap { display: flex; align-items: center; justify-content: center; height: 72px; }
.brand { display: flex; align-items: center; gap: 10px; color: #fff; text-decoration: none; }
.brand .name { font-size: 25px; font-weight: 800; text-transform: uppercase; }
.brand .light { font-weight: 300; }
.mainnav { position: sticky; top: 0; z-index: 10; background: #fff;
  box-shadow: 0 2px 10px rgba(30, 11, 94, .07); }
.tabs { display: flex; justify-content: space-between; max-width: 1040px; height: 58px;
  margin: 0 auto; padding: 0 8px; overflow-x: auto; }
.tabs a { position: relative; display: flex; align-items: center; padding: 0 14px;
  font-size: 16px; font-weight: 600; color: #333545; text-decoration: none; white-space: nowrap; }
.tabs a:hover { color: var(--brand-2); }
.tabs a[aria-current="page"] { color: var(--brand); }
.tabs a[aria-current="page"]::after { content: ""; position: absolute; left: 14px; right: 14px;
  bottom: 0; height: 3px; background: var(--accent); }
.card { background: var(--surface); border: 1px solid var(--border); border-radius: 6px;
  box-shadow: 0 1px 3px rgba(30, 11, 94, .06); }
.kicker { display: block; font-size: 15px; font-weight: 500; color: var(--brand-2);
  margin-bottom: 10px; text-decoration: none; }
.head { margin: 24px 0 20px; padding: 28px 32px; }
h1 { font-size: clamp(28px, 4vw, 40px); line-height: 1.2; font-weight: 400; margin: 0 0 12px; }
.head p { font: 17px/1.6 var(--text); color: #3d3f4f; margin: 0; max-width: 72ch; }
.layout { display: grid; grid-template-columns: minmax(0, 1fr) 320px; gap: 24px;
  align-items: start; }
article.post { padding: 32px 40px; }
article.post p, article.post li { font: 17.5px/1.75 var(--text); color: #34364a; }
article.post .chapo { font-size: 19px; color: var(--ink); }
article.post h2 { font-size: 24px; font-weight: 600; margin: 34px 0 10px; }
article.post h3 { font-size: 19px; font-weight: 600; margin: 24px 0 8px; }
article.post a { color: var(--accent-ink); text-underline-offset: 3px; }
article.post table { border-collapse: collapse; width: 100%; margin: 12px 0 18px;
  font-size: 15px; }
article.post th, article.post td { border-bottom: 1px solid var(--border); padding: 8px 10px;
  text-align: left; vertical-align: top; }
article.post th { color: var(--ink-2); font-weight: 600; }
.byline { display: flex; flex-wrap: wrap; gap: 6px 0; font-size: 13.5px; color: var(--ink-2);
  border-top: 1px solid var(--border); border-bottom: 1px solid var(--border); padding: 12px 0;
  margin: 0 0 26px; }
.byline > * + * { border-left: 1px solid var(--border); margin-left: 12px; padding-left: 12px; }
.byline .who { color: var(--accent-ink); font-weight: 600; }
.side { padding: 22px; position: sticky; top: 80px; }
.label { display: block; font-size: 15px; font-weight: 700; text-transform: uppercase;
  color: var(--accent); margin-bottom: 8px; }
.list { list-style: none; margin: 0; padding: 0; }
.list li { padding: 11px 0; border-bottom: 1px solid var(--border); }
.list li:last-child { border-bottom: 0; }
.list a { text-decoration: none; font-size: 16px; line-height: 1.35; }
.list a:hover { color: var(--brand-2); text-decoration: underline; }
.list .meta { font-size: 12.5px; color: var(--ink-3); margin-top: 3px; }
.category { padding: 26px 30px; margin-bottom: 24px; }
.category > h2 { position: relative; font-size: 22px; font-weight: 600; margin: 0 0 6px;
  padding-bottom: 10px; border-bottom: 1px solid var(--border); }
.category > h2::after { content: ""; position: absolute; left: 0; bottom: -1px; width: 56px;
  height: 3px; background: var(--accent); }
.category .entry { padding: 18px 0; border-bottom: 1px solid var(--border); }
.category .entry:last-child { border-bottom: 0; padding-bottom: 4px; }
.category h3 { font-size: 22px; font-weight: 400; line-height: 1.3; margin: 0 0 8px; }
.category h3 a { text-decoration: none; }
.category h3 a:hover { color: var(--brand-2); text-decoration: underline; }
.category .entry p { font: 16px/1.6 var(--text); color: #3d3f4f; margin: 0 0 8px; }
.category .meta { font-size: 13px; color: var(--ink-2); }
footer { margin: 48px 0 0; padding: 20px 0 40px; border-top: 3px solid var(--brand);
  font-size: 13px; color: var(--ink-3); }
footer a { color: var(--ink-2); }
@media (max-width: 960px) { .layout { grid-template-columns: minmax(0, 1fr); }
  .side { position: static; } .tabs { justify-content: flex-start; } }
@media (max-width: 720px) { .head, article.post, .category { padding: 22px 20px; }
  .brand .name { font-size: 19px; } .tabs { height: 48px; } .tabs a { font-size: 15px; } }
"""

LOGO = (
    '<svg width="36" height="36" viewBox="0 0 36 36" aria-hidden="true">'
    '<rect width="36" height="36" rx="8" fill="#2ea3dc"/>'
    '<path d="M7 25.5 13.5 18l5 4.5L27 11.5" fill="none" stroke="#fff" stroke-width="3" '
    'stroke-linecap="round" stroke-linejoin="round"/>'
    '<circle cx="27.5" cy="11" r="4" fill="#ffe100" stroke="#1e0b5e" stroke-width="1.6"/></svg>'
)
TABS = [
    ("/#aujourdhui", "Aujourd'hui"),
    ("/#energie", "Énergie"),
    ("/#bitcoin", "Bitcoin"),
    ("/#or", "Or"),
    ("/#etf", "ETF"),
    ("/#actualites", "Actualités"),
    ("/blog", "Blog"),
]


def _french_date(d: date) -> str:
    months = "janvier février mars avril mai juin juillet août septembre octobre novembre décembre"
    return f"{d.day} {months.split()[d.month - 1]} {d.year}"


def _author_html() -> str:
    e = html.escape
    name = e(settings.author_name)
    if settings.author_links:
        return f'<a class="who" href="{e(settings.author_links[0])}" rel="author">{name}</a>'
    return f'<span class="who">{name}</span>'


def credit_html() -> str:
    """« Conçu et réalisé par … » avec les liens vers ses profils (pied de toutes les pages)."""
    e = html.escape
    links = " · ".join(
        f'<a href="{e(url)}" rel="me noopener" target="_blank">{e(_link_label(url))}</a>'
        for url in settings.author_links
    )
    who = f"Conçu et réalisé par {e(settings.author_name)}" + (f" · {links}" if links else "")
    return f"<p><strong>{who}.</strong></p>"


def footer_html() -> str:
    return (
        f"<footer>{credit_html()}<p>Articles pédagogiques : ni conseil en investissement, ni "
        "prévision. Les chiffres des rubriques du site viennent de sources publiques citées "
        "sur la page d'accueil.</p></footer>"
    )


def _link_label(url: str) -> str:
    if "linkedin.com" in url:
        return "LinkedIn"
    if "github.com" in url:
        return "GitHub"
    return re.sub(r"^https?://(www\.)?", "", url).rstrip("/")


def _page(head: str, main: str) -> str:
    # Or et ETF : onglets absents du site quand leurs cours ne sont pas publiés (PUBLISH_ETF).
    hidden = set() if settings.publish_etf else {"/#or", "/#etf"}
    current = ' aria-current="page"'
    nav = "".join(
        f'<a href="{href}"{current if href == "/blog" else ""}>{label}</a>'
        for href, label in TABS
        if href not in hidden
    )
    return f"""<!doctype html>
<html lang="fr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
{head}
<link rel="alternate" type="application/rss+xml" title="{SITE_NAME} · Blog" href="/blog/rss.xml">
<style>{STYLE}</style>
</head>
<body>
<header class="masthead"><div class="wrap">
<a class="brand" href="/" aria-label="{SITE_NAME}, accueil">{LOGO}
<span class="name"><span class="light">Point</span> Marché</span></a>
</div></header>
<nav class="mainnav" aria-label="Rubriques"><div class="tabs">{nav}</div></nav>
<main class="wrap">
{main}
{footer_html()}
</main>
</body>
</html>
"""


def _entry_meta(post: Post) -> str:
    return f"{_french_date(post.published)} · {post.minutes} min de lecture"


def index_page() -> str:
    e = html.escape
    sections = []
    for key, name, view in CATEGORIES:
        items = [p for p in posts() if p.category == key]
        if not items:
            continue
        entries = "".join(
            f'<div class="entry"><h3><a href="{p.url}">{e(p.title)}</a></h3>'
            f"<p>{e(p.description)}</p>"
            f'<div class="meta">{_entry_meta(p)}</div></div>'
            for p in items
        )
        sections.append(
            f'<section class="category card" id="{key}"><h2>{name}</h2>{entries}'
            f'<p class="meta" style="margin:14px 0 0"><a href="/{view}">Voir les données '
            f"de la rubrique {name}</a></p></section>"
        )
    head = head_tags(
        f"Blog · {SITE_NAME} : comprendre les marchés de l'énergie, du bitcoin, de l'or",
        "Articles pédagogiques de cinq minutes : contrats forward, Endur, formation du prix du "
        "bitcoin et de l'or, ETF et grands indices. Par Fanny Boussard.",
        "/blog",
        "website",
        {
            "@type": "Blog",
            "name": f"Blog · {SITE_NAME}",
            "url": absolute("/blog"),
            "inLanguage": "fr-FR",
            "author": author(),
            "blogPost": [
                {
                    "@type": "BlogPosting",
                    "headline": p.title,
                    "url": absolute(p.url),
                    "datePublished": p.published.isoformat(),
                }
                for p in posts()
            ],
        },
    )
    main = (
        '<header class="head card"><span class="kicker">Blog</span>'
        "<h1>Comprendre les marchés, en cinq minutes</h1>"
        "<p>Deux articles par marché, classés par rubrique : comment se forment les prix, "
        "les contrats et les outils des professionnels. Écrits pour être lus entre deux "
        f"réunions. Par {_author_html()}.</p></header>" + "".join(sections)
    )
    return _page(head, main)


def post_page(post: Post) -> str:
    e = html.escape
    name = CATEGORY_NAMES[post.category]
    view = next(v for k, _, v in CATEGORIES if k == post.category)
    others = [p for p in posts() if p.slug != post.slug]
    # Colonne : d'abord la même rubrique, puis les autres.
    others.sort(key=lambda p: p.category != post.category)
    side = "".join(
        f'<li><a href="{p.url}">{e(p.title)}</a>'
        f'<div class="meta">{CATEGORY_NAMES[p.category]} · {p.minutes} min</div></li>'
        for p in others[:6]
    )
    # Le premier paragraphe est le chapô.
    body = post.body_html.replace("<p>", '<p class="chapo">', 1)
    head = head_tags(
        f"{post.title} · {SITE_NAME}",
        post.description,
        post.url,
        "article",
        {
            "@type": "BlogPosting",
            "headline": post.title,
            "description": post.description,
            "datePublished": post.published.isoformat(),
            "dateModified": post.published.isoformat(),
            "inLanguage": "fr-FR",
            "articleSection": name,
            "author": author(),
            "publisher": author(),
            "image": absolute("/img/og.png"),
            "mainEntityOfPage": absolute(post.url),
        },
    )
    main = f"""<div class="layout" style="margin-top:24px">
<article class="post card">
<a class="kicker" href="/blog#{post.category}">{name}</a>
<h1>{e(post.title)}</h1>
<p class="byline">{_author_html()}<span>Publié le {_french_date(post.published)}</span>
<span>Lecture : {post.minutes} min</span></p>
{body}
<p style="margin-top:28px"><a href="/{view}">Voir les données de la rubrique {name} →</a></p>
</article>
<aside class="side card"><span class="label">À lire aussi</span><ul class="list">{side}</ul>
<p style="margin:16px 0 0"><a class="kicker" href="/blog">Tous les articles</a></p></aside>
</div>"""
    return _page(head, main)


# --- Plan du site, robots, flux RSS ----------------------------------------------------------


def sitemap_xml() -> str:
    latest = max((p.published for p in posts()), default=None)
    urls = [("/", None), ("/blog", latest)] + [(p.url, p.published) for p in posts()]
    entries = "".join(
        f"<url><loc>{html.escape(absolute(path))}</loc>"
        + (f"<lastmod>{day.isoformat()}</lastmod>" if day else "")
        + "</url>"
        for path, day in urls
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{entries}</urlset>\n'
    )


def robots_txt() -> str:
    # /api/ : données brutes pour la page, sans intérêt dans les résultats de recherche.
    return f"User-agent: *\nAllow: /\nDisallow: /api/\n\nSitemap: {absolute('/sitemap.xml')}\n"


def rss_xml() -> str:
    e = html.escape
    items = "".join(
        f"<item><title>{e(p.title)}</title><link>{e(absolute(p.url))}</link>"
        f"<guid>{e(absolute(p.url))}</guid><description>{e(p.description)}</description>"
        f"<category>{CATEGORY_NAMES[p.category]}</category>"
        f"<pubDate>{p.published.strftime('%a, %d %b %Y')} 08:00:00 +0100</pubDate></item>"
        for p in posts()
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<rss version="2.0"><channel>'
        f"<title>{SITE_NAME} · Blog</title><link>{e(absolute('/blog'))}</link>"
        f"<description>{e(SITE_DESCRIPTION)}</description><language>fr-fr</language>"
        f"{items}</channel></rss>\n"
    )
