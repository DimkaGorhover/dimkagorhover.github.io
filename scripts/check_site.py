#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.12"
# dependencies = ["pyyaml"]
# ///
"""Regression test for the whole site: build it, then check every page.

    uv run scripts/check_site.py                     # run all checks, exit 1 on problems
    uv run scripts/check_site.py --shots / /posts/   # only take screenshots for a visual review

Checks: posts, the CV, the projects and the menu are really on their pages; post lists, RSS, search index, sitemap and tag pages agree with the
front matter; internal links, anchors and files exist; no leftover TODO; in a
real browser at phone, tablet and laptop widths nothing overflows, every image
and diagram loads and the console has no errors. Drafts are included.
Needs `hugo` and `agent-browser`.
"""

import argparse
import functools
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import tomllib
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

import yaml

ROOT = Path(__file__).resolve().parent.parent
VIEWPORTS = {"phone": (390, 844), "tablet": (820, 1180), "laptop": (1440, 900)}
WORKERS = 4
SESSION = f"check-site-{os.getpid()}"  # two runs at once must not share a browser
FULL_PAGE_SHOTS = ("/", "/posts/", "/cv/")

# Runs in the page. Lazy media is forced to load, then given 10 s to finish.
PAGE_CHECK = """(async () => {
  const media = [...document.querySelectorAll('img, iframe')];
  media.forEach(e => e.loading = 'eager');
  const name = e => (e.getAttribute('src') || '').split('/').pop().slice(0, 80);
  // SeeCode draws an svg.sc-svg; an iframe from another site can't be inspected.
  const ready = e => {
    if (e.tagName === 'IMG') return e.complete && e.naturalWidth > 0;
    if (new URL(e.src, location).origin !== location.origin) return true;
    // Until its font stylesheet has arrived, the frame has the drawing but paints nothing.
    if (!e.contentDocument || e.contentDocument.readyState !== 'complete') return false;
    const svg = e.contentDocument.querySelector('svg.sc-svg');
    return !!svg && svg.getBoundingClientRect().height > 50 && !!svg.querySelector('rect, path, circle, polygon');
  };
  const end = Date.now() + 10000;
  while (!media.every(ready) && Date.now() < end) await new Promise(r => setTimeout(r, 50));
  const out = media.filter(e => !ready(e)).map(e => 'did not load: ' + name(e));
  const width = document.documentElement.clientWidth;
  const contained = e => {
    for (let p = e.parentElement; p && p !== document.body; p = p.parentElement)
      if (getComputedStyle(p).overflowX !== 'visible') return true;
    return false;
  };
  const all = [...document.querySelectorAll('main *')].filter(e => e.getClientRects().length && !contained(e));
  // An element can stick out itself, or hold a word too long to wrap.
  const wide = all.find(e => e.getBoundingClientRect().right > width + 1)
    || all.findLast(e => getComputedStyle(e).overflowX === 'visible' && e.clientWidth
      && e.getBoundingClientRect().left + e.scrollWidth > width + 1);
  if (wide || document.documentElement.scrollWidth > width + 1)
    out.push('wider than the screen: ' + (wide
      ? '<' + wide.tagName.toLowerCase() + '> ' + (name(wide) || wide.textContent.trim().slice(0, 60))
      : 'something outside <main>'));
  return out;
})()"""


class Page(HTMLParser):
    """The parts of a built page the checks need."""

    def __init__(self, html: str):
        super().__init__()
        self.ids: set[str] = set()
        self.refs: list[str] = []
        self.links: list[tuple[str, str]] = []  # (href, text)
        self.meta: dict[str, str] = {}
        self.h1 = ""
        self.text = ""
        self.redirect = False
        self._open: list[tuple[str, str]] = []
        self._text: dict[str, str] = {}
        self._hidden = False
        self.feed(html)
        self.close()
        self.text = plain(self.text)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        self._hidden = tag in ("script", "style")
        self.ids.update(v for v in (a.get("id"), a.get("name") if tag == "a" else None) if v)
        if tag == "meta" and a.get("http-equiv") == "refresh":
            self.redirect = True
        if tag == "meta" and (key := a.get("property") or a.get("name")):
            self.meta.setdefault(key, a.get("content") or "")
        # preconnect/dns-prefetch links name a host, not a file
        if not (tag == "link" and "pre" in (a.get("rel") or "")):
            self.refs += [a[k] for k in ("href", "src") if a.get(k)]
        self.refs += [
            part.split()[0] for part in (a.get("srcset") or "").split(",") if part.strip()
        ]
        if tag in ("a", "h1"):
            self._open.append((tag, a.get("href") or ""))
            self._text[tag] = ""

    def handle_data(self, data):
        if not self._hidden:
            self.text += data
        for tag, _ in self._open:
            self._text[tag] += data

    def handle_endtag(self, tag):
        self._hidden = False
        if self._open and self._open[-1][0] == tag:
            _, href = self._open.pop()
            text = plain(self._text[tag])
            if tag == "a":
                self.links.append((href, text))
            elif not self.h1:
                self.h1 = text


def plain(text: str) -> str:
    """Collapse whitespace and undo the typographic quotes Hugo may add."""
    return " ".join(text.translate(str.maketrans("‘’“”", "''\"\"")).split())


def load_pages(site: Path) -> dict[str, Page]:
    """URL path -> page, without the redirect stubs Hugo writes for aliases and /page/1/."""
    pages = {}
    for file in sorted(site.rglob("*.html")):
        rel = file.relative_to(site).as_posix()
        if rel.startswith("diagrams/"):
            continue
        page = Page(file.read_text())
        if not page.redirect:
            pages["/" + rel.removesuffix("index.html")] = page
    return pages


def load_posts(content: Path) -> list[dict]:
    """Front matter of every post, newest first."""
    posts = []
    for file in content.glob("posts/*/index.md"):
        parts = file.read_text().split("---\n", 2)
        meta = yaml.safe_load(parts[1]) if len(parts) == 3 else {}
        if missing := [key for key in ("title", "date", "description") if not meta.get(key)]:
            sys.exit(f"{file}: no {', '.join(missing)} in the YAML front matter")
        posts.append({**meta, "path": f"/posts/{file.parent.name}/", "file": file, "body": parts[2]})
    return sorted(posts, key=lambda p: str(p["date"]), reverse=True)


def check_links(site: Path, pages: dict[str, Page], base: str, live: str = "") -> list[str]:
    """`live` is the address of the published site; links to it are internal too."""
    problems = [
        f"/{file.relative_to(site)}: file is cut off"
        for file in sorted(site.glob("diagrams/*.html"))
        if not file.read_text().rstrip().endswith("</html>")
    ]
    for path, page in pages.items():
        for ref in dict.fromkeys(page.refs):
            full = urljoin(base + path, ref)
            url = urlsplit(base + full.removeprefix(live) if live and full.startswith(live + "/") else full)
            if f"{url.scheme}://{url.netloc}" != base:
                continue
            target = unquote(url.path)
            file = site / target.lstrip("/")
            if not (file.is_file() or (file / "index.html").is_file()):
                problems.append(f"{path}: broken link {ref}")
            elif url.fragment and target in pages and unquote(url.fragment) not in pages[target].ids:
                problems.append(f"{path}: no such anchor {ref}")
    return problems


def check_content(pages: dict[str, Page], posts: list[dict], cv: dict, projects: list[dict]) -> list[str]:
    """A broken layout can build a valid but empty page, so look for the content itself."""
    expected = {
        "/cv/": [job[key] for job in cv["experience"] for key in ("position", "company")]
        + [school["degree"] for school in cv["education"]],
        "/awesome/": [project["id"] for project in projects],
    }
    problems = []
    for post in posts:
        headings = re.findall(r"^## (.+)$", post["body"], re.M)
        expected[post["path"]] = [heading.replace("`", "") for heading in headings]
        if post["path"] in pages and len(pages[post["path"]].text) < len(post["body"]) / 2:
            problems.append(f"{post['path']}: most of the article text is missing")
    for path, texts in expected.items():
        if path in pages:
            problems += [f"{path}: text is missing: {t}" for t in texts if plain(t) not in pages[path].text]
        elif path in ("/cv/", "/awesome/"):
            problems.append(f"{path}: page was not built")
    return problems


def check_menu(pages: dict[str, Page], targets: list[str]) -> list[str]:
    return [
        f"{path}: no menu link to {target}"
        for path, page in pages.items()
        for target in targets
        if target not in {urlsplit(href).path for href, _ in page.links}
    ]


def check_posts(site: Path, pages: dict[str, Page], posts: list[dict], base: str, recent: int) -> list[str]:
    """Every place that shows a post must agree with its front matter."""
    problems = []

    def listed(page: str) -> dict[str, str]:
        links = pages[page].links if page in pages else []
        found = {}
        for href, text in links:
            path = urlsplit(urljoin(base + page, href)).path
            if text and re.fullmatch(r"/posts/[^/]+/", path):
                found.setdefault(path, text)
        return found

    def read(name: str, default: str = "") -> str:
        return (site / name).read_text() if (site / name).is_file() else default

    search = {urlsplit(i["permalink"]).path: plain(i["title"]) for i in json.loads(read("index.json", "[]"))}
    rss, sitemap = read("index.xml"), read("sitemap.xml")
    archive, home = listed("/posts/"), listed("/")

    for post in posts:
        path, title = post["path"], plain(str(post["title"]))
        say = lambda text: problems.append(f"{path}: {text}")  # noqa: E731
        for number, line in enumerate(post["file"].read_text().splitlines(), 1):
            if re.search(r"\bTODO\b", line):
                say(f"leftover TODO in index.md line {number}")
        for draft in (p["path"] for p in posts if p.get("draft") and not post.get("draft")):
            if re.search(rf"{draft.rstrip('/')}(?![\w-])", post["body"]):
                say(f"links to the draft {draft}, which is not on the live site")
        if path not in pages:
            say("page was not built (is the date in the future?)")
            continue
        page = pages[path]
        if page.h1 != title:
            say(f"heading is {page.h1!r}, front matter says {title!r}")
        if plain(page.meta.get("description", "")) != plain(post["description"]):
            say("meta description differs from the front matter")
        image = urlsplit(page.meta.get("og:image", "")).path
        if not image or not (site / image.lstrip("/")).is_file():
            say(f"link preview image is missing: {image or 'no og:image'}")
        places = {"/posts/": archive, "the search index": search}
        for tag in post.get("tags") or []:
            # shortcut: handles letters, digits, spaces and dots; copy Hugo's urlize for a tag like "C#"
            url = f"/tags/{str(tag).lower().replace(' ', '-')}/"
            places[url] = listed(url)
        for place, entries in places.items():
            if path not in entries:
                say(f"not listed in {place}")
            elif entries[path] != title:
                say(f"{place} shows the title {entries[path]!r}")
        for place, text in (("RSS", rss), ("the sitemap", sitemap)):
            if f"{path}<" not in text:
                say(f"not listed in {place}")

    # Posts of the same day may come in any order, so compare dates, not paths.
    dates = {p["path"]: str(p["date"]) for p in posts}
    for place, entries, expected in (("/posts/", archive, posts), ("/", home, posts[:recent])):
        shown = [dates.get(path, f"unknown post {path}") for path in entries]
        if shown != [str(p["date"]) for p in expected]:
            problems.append(f"{place}: posts are not the {len(expected)} newest, newest first")
    return problems


def browser(session: str, commands: list[list[str]]) -> list[dict]:
    result = subprocess.run(
        ["agent-browser", "--session", session, "batch", "--json"],
        input=json.dumps(commands), capture_output=True, text=True, timeout=300,
    )
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:
        sys.exit(f"agent-browser failed: {result.stderr or result.stdout}")


def check_in_browser(paths: list[str], base: str) -> list[str]:
    def run(worker: int) -> list[str]:
        session, problems = f"{SESSION}-{worker}", []
        try:
            for path in paths[worker::WORKERS]:
                problems += check_page(session, path, base)
        finally:
            subprocess.run(["agent-browser", "--session", session, "close"], capture_output=True)
        return problems

    with ThreadPoolExecutor(WORKERS) as pool:
        return sorted(p for found in pool.map(run, range(WORKERS)) for p in found)


def check_page(session: str, path: str, base: str) -> list[str]:
    commands, labels = [["console", "--clear"], ["errors", "--clear"]], ["", ""]
    for name, (width, height) in VIEWPORTS.items():
        commands += [["set", "viewport", str(width), str(height)], ["open", base + path], ["eval", PAGE_CHECK]]
        labels += [name] * 3
    commands += [["console"], ["errors"]]
    labels += ["console", "console"]
    problems = []
    for command, label, reply in zip(commands, labels, browser(session, commands), strict=True):
        result = reply.get("result") or {}
        if not reply.get("success"):
            problems.append(f"{path} [{label}]: {command[0]} failed: {reply.get('error')}")
        elif command[0] == "eval":
            problems += [f"{path} [{label}]: {text}" for text in result["result"]]
        elif command == ["console"]:
            problems += [
                f"{path} [console]: {m['text'][:200]}" for m in result["messages"] if m["type"] == "error"
            ]
        elif command == ["errors"]:
            problems += [f"{path} [console]: {e['text'][:200]}" for e in result["errors"]]
    return list(dict.fromkeys(problems))


def take_shots(paths: list[str], base: str, out: Path) -> None:
    """The top of each page (the lists and the CV in full) plus every diagram, per screen size and theme."""
    session = f"{SESSION}-shots"
    try:
        for path in paths:
            slug = path.strip("/").replace("/", "-") or "home"
            for size, (width, height) in VIEWPORTS.items():
                for theme in ("light", "dark"):
                    prefix = out / f"{slug}-{size}-{theme}"
                    # Reduced motion shows SeeCode diagrams complete, not halfway through their entrance.
                    replies = browser(session, [
                        ["set", "viewport", str(width), str(height), "2"],
                        ["set", "media", theme, "reduced-motion"],
                        ["open", base + path],
                        ["eval", PAGE_CHECK],
                        ["eval", "[...document.querySelectorAll('article .article-content :is(img, iframe)')]"
                                 ".map((e, i) => e.id = 'shot-' + i)"],
                        ["screenshot", f"{prefix}-page.png", *(["--full"] if path in FULL_PAGE_SHOTS else [])],
                    ])
                    if failed := [r for r in replies if not r.get("success")]:
                        sys.exit(f"{path}: {failed[0].get('error')}")
                    ids = replies[4]["result"]["result"]
                    shots = [
                        command for i in ids for command in (
                            ["scrollintoview", f"#{i}"],
                            ["wait", "300"],
                            ["screenshot", f"#{i}", f"{prefix}-{i.replace('shot', 'diagram')}.png"],
                        )
                    ]
                    if shots and not all(r.get("success") for r in browser(session, shots)):
                        sys.exit(f"{path}: could not take a diagram screenshot")
    finally:
        subprocess.run(["agent-browser", "--session", session, "close"], capture_output=True)


class Server(ThreadingHTTPServer):
    request_queue_size = 128  # the default of 5 drops connections when several pages load at once

    def handle_error(self, *args):
        pass  # the browser leaves a page while it still downloads; a missing file is found by check_links


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--shots", nargs="+", metavar="PATH", help="only screenshot these pages, e.g. / /posts/")
    args = parser.parse_args()
    if missing := [tool for tool in ("hugo", "agent-browser") if not shutil.which(tool)]:
        parser.error(f"not installed: {', '.join(missing)}")
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))  # so a killed run still closes its browsers

    with tempfile.TemporaryDirectory() as tmp:
        site = Path(tmp)
        server = Server(("127.0.0.1", 0), functools.partial(QuietHandler, directory=tmp))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"
        # The development environment leaves out the analytics script.
        build = subprocess.run(
            ["hugo", "--environment", "development", "--buildDrafts", "--printPathWarnings",
             "--baseURL", base + "/", "--destination", tmp],
            cwd=ROOT, capture_output=True, text=True,
        )
        log = build.stdout + build.stderr
        if build.returncode:
            print(log)
            return 1
        pages = load_pages(site)

        if args.shots:
            if unknown := [p for p in args.shots if p not in pages]:
                parser.error(f"no such page: {', '.join(unknown)}")
            out = Path(tempfile.mkdtemp(prefix="site-shots-"))
            take_shots(args.shots, base, out)
            print(*sorted(out.iterdir()), sep="\n")
            return 0

        def data(name: str) -> dict:
            return yaml.safe_load((ROOT / "data" / name).read_text())

        config = {
            name: tomllib.loads((ROOT / f"config/_default/{name}.toml").read_text())
            for name in ("hugo", "params", "menus.en")
        }
        posts = load_posts(ROOT / "content")
        problems = [f"build: {line}" for line in log.splitlines() if line.startswith(("WARN", "ERROR"))]
        problems += check_links(site, pages, base, config["hugo"]["baseURL"].rstrip("/"))
        problems += check_menu(pages, [f"/{item['pageRef']}/" for item in config["menus.en"]["main"]])
        problems += check_content(
            pages, posts, data("cv.yaml"), data("projects.yaml")["projects"] + data("sites.yaml")["sites"]
        )
        problems += check_posts(site, pages, posts, base, config["params"]["homepage"]["showRecentItems"])
        problems += check_in_browser(list(pages), base)

    drafts = [p["path"] for p in posts if p.get("draft")]
    if drafts:
        print("Drafts, not published yet:", *drafts)
    print(*problems, sep="\n")
    print(f"{len(pages)} pages, {len(posts)} posts, {len(VIEWPORTS)} screen sizes: {len(problems)} problems")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
