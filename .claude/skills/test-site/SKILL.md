---
name: test-site
description: Regression-test the Hugo site on phone, tablet and laptop sizes, and review changed pages and article diagrams by eye. Use after changing content, an article, a diagram, data/cv.yaml, data/projects.yaml, config or layouts, or when asked to test/check/verify the site or an article.
---

# Test the site

Two parts, always in this order: the script covers **every** page, then you look
at the pages that **changed**. A passing script does not replace looking, and
good screenshots do not replace the script.

## 1. Regression script

```bash
uv run scripts/check_site.py
```

It builds the site itself, drafts included, so no dev server is needed. It takes
about 10 seconds. Your change must not add a problem, and the goal is exit 0. It
checks:

- the build has no warnings
- the text of every post, every job in the CV, every project on `/awesome/` and
  the menu are really on their pages
- every post agrees with its front matter in all the places that show it: the
  post page, `/posts/`, the home page (5 newest), RSS, the search index, the
  sitemap, its tag pages and the link preview image
- internal links, `#anchors` and files exist, no published post links to a draft,
  and no `TODO` is left in a post
- at 390, 820 and 1440 px wide: nothing is wider than the screen, every image
  and diagram loads, and the console has no errors

If `agent-browser` is missing: `brew install agent-browser`, then
`agent-browser install`.

**When it reports a problem:**

- Caused by your change: fix it and run the script again.
- Already there before your change: do not fix it and do not weaken the check.
  List it for the author and ask. If you are not sure, test the last commit:

  ```bash
  old=$(mktemp -d)/site
  git worktree add --detach "$old" HEAD
  git -C "$old" submodule update --init
  cp scripts/check_site.py "$old/scripts/"
  uv run "$old/scripts/check_site.py"
  git worktree remove --force "$old"
  ```

- Wrong report: fix the script and add a case to `scripts/test_check_site.py`.

## 2. Visual review

Always review the changed pages, and `/` and `/posts/` when a post changed. After
a change to a layout, the config or CSS, add one page of each kind: `/cv/`,
`/awesome/`, a post with SVG diagrams and a post with SeeCode diagrams.

```bash
uv run scripts/check_site.py --shots /posts/<slug>/ / /posts/
```

This prints the paths of the screenshots: each page (`...-page.png`) and every
image or diagram in it (`...-diagram-0.png` is the first), for phone, tablet and
laptop, in light and dark. `/`, `/posts/` and `/cv/` are shown in full, other
pages only at the top. Read them. For an article with many diagrams, read
every diagram in `phone-light` and `laptop-dark`, and the other variants of any
that look doubtful.

**Page:** the title, date and order in the lists are right, the menu fits, tables
and code blocks can be read on a phone, nothing is cut off.

When text, a table or a code block changed inside a post, scroll to it and look at
that place too:

```bash
hugo server --buildDrafts   # background task, port 1313, unless it already runs
agent-browser --session review set viewport 390 844 2
agent-browser --session review open http://localhost:1313/posts/<slug>/
agent-browser --session review scrollintoview "#<heading-id>"
agent-browser --session review screenshot
agent-browser --session review close
```

**Every diagram:**

- It says the same as the text around it: names, numbers, order, and the
  direction of every arrow. Read the paragraph next to the picture.
- Its idea comes across in about five seconds without the text.
- Labels can be read on a phone. Nothing overlaps, no line runs through a
  label, and no text leaves its box.
- In dark mode no text or line disappears, and the white box has the same shape
  as the other diagrams on the page.
- Colours mean the same in all diagrams of the article, for example v1 blue and
  v2 green, and they use one tool unless the author chose two.
- The alt text (or the SeeCode `title`) describes what the picture shows now,
  not an older version of it.

**Other pages by content:** `/cv/` shows its entries in the order of
`data/cv.yaml`; the filter on `/awesome/` still narrows the list (type in it once).

## 3. Report

Say what the script printed (its last line, and every problem), which pages,
sizes and themes you looked at, what you found, and what you did not check.
Stop the dev server if you started it.
