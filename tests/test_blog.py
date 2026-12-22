"""Blog et référencement : articles, pages rendues côté serveur, plan du site, balises."""

import json
import re
from xml.etree import ElementTree

import pytest
from fastapi.testclient import TestClient

from energy_briefing.web import app as web
from energy_briefing.web import blog

client = TestClient(web.app)  # sans « with » : pas de démarrage, pas de base de données


def test_every_category_has_two_articles_in_order():
    posts = blog.posts()
    assert [p.category for p in posts] == ["energie"] * 2 + ["bitcoin"] * 2 + ["or"] * 2 + [
        "etf"
    ] * 2
    for p in posts:
        assert 140 <= len(p.description) <= 160, p.slug
        assert 4 <= p.minutes <= 7, p.slug  # « cinq minutes de lecture »
        assert "<h1" not in p.body_html, p.slug  # le titre vient de l'en-tête


def test_internal_links_point_to_existing_pages():
    slugs = {p.slug for p in blog.posts()}
    views = {"#aujourdhui", "#energie", "#agriculture", "#bitcoin", "#or", "#etf", "#actualites"}
    for p in blog.posts():
        for href in re.findall(r'href="([^"]+)"', p.body_html):
            if href.startswith("/blog/"):
                assert href.removeprefix("/blog/") in slugs, (p.slug, href)
            else:
                assert href.removeprefix("/") in views, (p.slug, href)


def test_front_matter_accepts_a_colon_in_the_title(tmp_path):
    path = tmp_path / "un-article.md"
    path.write_text(
        "---\ntitle: Endur : un logiciel\ndescription: d\ncategory: energie\norder: 1\n"
        "date: 2026-12-17\n---\nTexte.\n",
        encoding="utf-8",
    )
    post = blog.parse(path)
    assert post.title == "Endur : un logiciel" and post.url == "/blog/un-article"


def test_blog_index_lists_articles_by_category():
    page = client.get("/blog")
    assert page.status_code == 200
    html = page.text
    order = [html.index(f'id="{key}"') for key, _, _ in blog.CATEGORIES]
    assert order == sorted(order)
    for p in blog.posts():
        assert f'href="{p.url}"' in html
    assert '<a href="/blog" aria-current="page">Blog</a>' in html


def test_article_page_is_indexable():
    post = blog.posts()[0]
    page = client.get(post.url)
    assert page.status_code == 200
    html = page.text
    assert f'<link rel="canonical" href="{blog.absolute(post.url)}">' in html
    data = json.loads(re.search(r'application/ld\+json">(.*?)</script>', html).group(1))
    assert data["@type"] == "BlogPosting" and data["author"]["name"] == "Fanny Boussard"
    assert data["headline"] == post.title


@pytest.mark.parametrize("slug", ["inconnu", "..%2F..%2Fetc%2Fhosts", "Majuscules"])
def test_unknown_or_invalid_slug_is_404(slug):
    assert client.get(f"/blog/{slug}").status_code == 404


def test_home_page_gets_seo_tags_and_author_credit():
    html = client.get("/").text
    assert "<!--SEO-->" not in html and "<!--AUTHOR-->" not in html
    assert '<link rel="canonical" href="https://' in html
    assert '"@type": "WebSite"' in html
    assert "Conçu et réalisé par Fanny Boussard" in html
    assert '<a href="/blog">Blog</a>' in html


def test_sitemap_lists_home_blog_and_every_article():
    xml = client.get("/sitemap.xml")
    assert xml.headers["content-type"].startswith("application/xml")
    ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    locs = [e.text for e in ElementTree.fromstring(xml.content).findall("s:url/s:loc", ns)]
    assert len(locs) == 2 + len(blog.posts())
    assert blog.absolute("/blog/qu-est-ce-qu-un-etf") in locs


def test_robots_points_to_sitemap_and_hides_the_api():
    text = client.get("/robots.txt").text
    assert "Disallow: /api/" in text
    assert f"Sitemap: {blog.absolute('/sitemap.xml')}" in text


def test_rss_feed_is_valid_xml():
    rss = ElementTree.fromstring(client.get("/blog/rss.xml").content)
    assert len(rss.findall("channel/item")) == len(blog.posts())


def test_json_ld_cannot_close_its_script_tag():
    tags = blog.head_tags("t", "d", "/", "website", {"name": "</script><script>alert(1)"})
    assert tags.count("</script>") == 1  # seule la vraie balise de fin
    assert "<\\/script><script>alert(1)" in tags
