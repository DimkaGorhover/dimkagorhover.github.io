import json
from datetime import date

import pytest

from check_site import Page, check_content, check_links, check_menu, check_posts, load_pages, load_posts

BASE = "http://127.0.0.1:1"
POSTS = [("new", "It's new", date(2026, 2, 1)), ("old", "Old", date(2026, 1, 1))]


def build(tmp_path):
    """A tiny content directory and the correct site for it."""
    site = tmp_path / "site"
    links = "".join(f'<a href="/posts/{slug}/">{title}</a>' for slug, title, _ in POSTS)
    locs = "".join(f"<loc>{BASE}/posts/{slug}/</loc>" for slug, _, _ in POSTS)
    files = {
        "index.html": links,
        "posts/index.html": links,
        "tags/java/index.html": links,
        "page/1/index.html": '<meta http-equiv="refresh" content="0; url=/">',
        "social.png": "png",
        "index.xml": locs,
        "sitemap.xml": locs,
        "index.json": json.dumps([{"permalink": f"/posts/{s}/", "title": t} for s, t, _ in POSTS]),
    }
    for slug, title, day in POSTS:
        files[f"posts/{slug}/index.html"] = (
            f'<meta name="description" content="About {slug}">'
            f'<meta property="og:image" content="{BASE}/social.png">'
            f'<h1 id="top">{title.replace("'", "’")}</h1><a href="#top">up</a>'
        )
        post = tmp_path / f"content/posts/{slug}/index.md"
        post.parent.mkdir(parents=True)
        post.write_text(f'---\ntitle: "{title}"\ndate: {day}\ndescription: About {slug}\ntags: [Java]\n---\nText\n')
    for name, text in files.items():
        (site / name).parent.mkdir(parents=True, exist_ok=True)
        (site / name).write_text(text)
    return site


def problems(tmp_path, site):
    pages = load_pages(site)
    posts = load_posts(tmp_path / "content")
    return check_links(site, pages, BASE) + check_posts(site, pages, posts, BASE, recent=5)


def test_correct_site_has_no_problems(tmp_path):
    site = build(tmp_path)
    assert problems(tmp_path, site) == []
    assert "/page/1/" not in load_pages(site)


@pytest.mark.parametrize(
    ("file", "old", "new", "expected"),
    [
        ("posts/index.html", "Old", "Older name", "/posts/old/: /posts/ shows the title 'Older name'"),
        ("tags/java/index.html", "/posts/old/", "/", "/posts/old/: not listed in /tags/java/"),
        ("index.json", "/posts/old/", "/", "/posts/old/: not listed in the search index"),
        ("index.xml", "/posts/old/", "/", "/posts/old/: not listed in RSS"),
        ("sitemap.xml", "/posts/old/", "/", "/posts/old/: not listed in the sitemap"),
        ("index.html", "/posts/old/", "/", "/: posts are not the 2 newest, newest first"),
        ("posts/old/index.html", ">Old<", ">Other<", "/posts/old/: heading is 'Other', front matter says 'Old'"),
        ("posts/old/index.html", "About", "On", "/posts/old/: meta description differs from the front matter"),
        ("posts/old/index.html", "social", "gone", "/posts/old/: link preview image is missing: /gone.png"),
        ("posts/old/index.html", "#top", "#gone", "/posts/old/: no such anchor #gone"),
        ("posts/old/index.html", "#top", "/gone/", "/posts/old/: broken link /gone/"),
        ("../content/posts/old/index.md", "Text", "`TODO x`", "/posts/old/: leftover TODO in index.md line 7"),
    ],
)
def test_one_fault_gives_one_problem(tmp_path, file, old, new, expected):
    target = build(tmp_path) / file
    text = target.read_text()
    assert old in text
    target.write_text(text.replace(old, new))
    assert problems(tmp_path, tmp_path / "site") == [expected]


def test_post_missing_from_the_archive_is_reported(tmp_path):
    site = build(tmp_path)
    (site / "posts/index.html").write_text('<a href="/posts/new/">It\'s new</a>')
    assert "/posts/old/: not listed in /posts/" in problems(tmp_path, site)


def test_wrong_order_is_reported(tmp_path):
    site = build(tmp_path)
    (site / "posts/index.html").write_text('<a href="/posts/old/">Old</a><a href="/posts/new/">It\'s new</a>')
    assert problems(tmp_path, site) == ["/posts/: posts are not the 2 newest, newest first"]


def test_page_that_was_not_built_is_reported(tmp_path):
    site = build(tmp_path)
    (site / "posts/old/index.html").unlink()
    assert "/posts/old/: page was not built (is the date in the future?)" in problems(tmp_path, site)


def test_links_outside_the_site_are_ignored(tmp_path):
    site = build(tmp_path)
    (site / "x.html").write_text('<a href="https://example.com/gone">x</a><a href="mailto:a@example.com">y</a>')
    assert check_links(site, load_pages(site), BASE) == []


def test_page_reads_srcset():
    assert Page('<img src="a.png" srcset="b.png 1x, c.png 2x">').refs == ["a.png", "b.png", "c.png"]


def test_emptied_pages_are_reported(tmp_path):
    cv = {"experience": [{"position": "Engineer", "company": "Acme"}], "education": [{"degree": "Master"}]}
    posts = [{"path": "/posts/a/", "body": "## Use `rbw`\n" + "word " * 50}]
    full = {
        "/cv/": Page("<p>Engineer at Acme, Master</p>"),
        "/awesome/": Page("<li>owner/repo</li>"),
        "/posts/a/": Page("<h2>Use <code>rbw</code></h2>" + "word " * 50),
    }
    assert check_content(full, posts, cv, [{"id": "owner/repo"}]) == []
    empty = {path: Page("<h1>Title</h1><script>Engineer owner/repo</script>") for path in full}
    assert check_content(empty, posts, cv, [{"id": "owner/repo"}]) == [
        "/posts/a/: most of the article text is missing",
        "/cv/: text is missing: Engineer",
        "/cv/: text is missing: Acme",
        "/cv/: text is missing: Master",
        "/awesome/: text is missing: owner/repo",
        "/posts/a/: text is missing: Use rbw",
    ]


def test_missing_menu_link_is_reported():
    pages = {"/": Page('<a href="/cv/">CV</a>')}
    assert check_menu(pages, ["/cv/", "/posts/"]) == ["/: no menu link to /posts/"]


def test_published_post_must_not_link_to_a_draft(tmp_path):
    site = build(tmp_path)
    draft, post = (tmp_path / f"content/posts/{slug}/index.md" for slug in ("new", "old"))
    draft.write_text(draft.read_text().replace("tags:", "draft: true\ntags:"))
    post.write_text(post.read_text() + "[next](/posts/new/) [other](/posts/newer/)")
    assert problems(tmp_path, site) == ["/posts/old/: links to the draft /posts/new/, which is not on the live site"]


def test_links_to_the_live_address_are_checked(tmp_path):
    site = build(tmp_path)
    (site / "x.html").write_text('<a href="https://me.example/gone/">x</a><a href="https://me.example/posts/old/">y</a>')
    assert check_links(site, load_pages(site), BASE, "https://me.example") == [
        "/x.html: broken link https://me.example/gone/"
    ]


def test_cut_off_diagram_file_is_reported(tmp_path):
    site = build(tmp_path)
    (site / "diagrams").mkdir()
    (site / "diagrams/a.html").write_text("<html><svg>")
    assert check_links(site, load_pages(site), BASE) == ["/diagrams/a.html: file is cut off"]


def test_missing_front_matter_field_names_the_file(tmp_path):
    build(tmp_path)
    (tmp_path / "content/posts/old/index.md").write_text("---\ntitle: Old\n---\nText\n")
    with pytest.raises(SystemExit, match="old/index.md: no date, description"):
        load_posts(tmp_path / "content")
