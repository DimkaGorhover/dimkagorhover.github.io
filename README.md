# dimkagorhover.github.io

Personal site: CV + blog. Static site built with [Hugo](https://gohugo.io/)
and the [Blowfish](https://blowfish.page/) theme, deployed to GitHub Pages.

## Prerequisites

- [mise](https://mise.jdx.dev/) (`brew install mise`) — installs the pinned
  Hugo extended version from `mise.toml` via `mise install`
- Clone with submodules: `git clone --recurse-submodules` (or run
  `git submodule update --init` after a plain clone — the theme lives in
  `themes/blowfish`)

## Everyday tasks

| Task                  | How                                                          |
| --------------------- | ------------------------------------------------------------ |
| Run locally           | `mise run serve` → <http://localhost:1313> (drafts included) |
| Add a CV entry        | Append to `experience:` in `data/cv.yaml` (newest first)     |
| Write a post          | Create `content/posts/<slug>/index.md` (see below)           |
| Add a project         | `uv run scripts/add_project.py owner/repo "Category"`        |
| Refresh projects data | `mise run refresh-projects`                                  |
| Production build      | `mise run build`                                             |

## Writing a post

```
content/posts/my-post/
└─ index.md
```

```markdown
---
title: "My Post"
date: 2026-08-03
description: "One or two sentences for the search results and link previews."
tags: ["java"]
draft: true          # remove when ready to publish
---

Content here. Images go next to index.md and are referenced by filename.
```

For a picture in link previews (Telegram, Slack, LinkedIn), export the post's
main diagram as a 1200x630 PNG (messengers don't show SVG), save it next to
`index.md` as `social.png` and add `images: ["social.png"]` to the front
matter. Without it the preview shows the shared `static/social-card.png`.
Don't name the file `featured`, `cover` or `thumbnail`: the theme would also
show it in post lists.

## CV

All CV content lives in [`data/cv.yaml`](data/cv.yaml) — about, contacts,
skills, experience, education, languages. The page at `/cv` is rendered from
it by `layouts/shortcodes/cv.html`. Years of experience are computed from
`first_working_year`, so they never go stale.

## Projects

The starred-projects catalog lives in [`data/projects.yaml`](data/projects.yaml)
and [`data/categories.yaml`](data/categories.yaml). The page at `/awesome` is
rendered from them by `layouts/shortcodes/projects.html`, with a client-side
filter.

Add one repo (categories must already exist in `data/categories.yaml`; the
rest is fetched from GitHub and the file is re-sorted by stars):

```
uv run scripts/add_project.py apache/iceberg "Storage" "Java & JVM"
```

Refresh it with live GitHub metadata (requires `gh auth status` to be logged
in):

```
uv run scripts/refresh_projects.py
```

Run the script tests:

```
uv run --with pytest --with pyyaml pytest scripts/
```

## Colors / theming

The color scheme is set in `config/_default/params.toml`:

```toml
colorScheme = "ocean"
```

Built-in schemes: `blowfish`, `avocado`, `fire`, `ocean`, `forest`,
`princess`, `neon`, `bloody`, `terminal`, `marvel`, `noir`, `autumn`,
`congo`, `slate`, `github`, `one-light`. To define your own palette, create
`assets/css/schemes/<name>.css` (copy one from
`themes/blowfish/assets/css/schemes/` and change the color values), then set
`colorScheme = "<name>"`. Docs: <https://blowfish.page/docs/getting-started/#colour-schemes>

Other appearance settings (light/dark default, homepage layout, header
style) are in `params.toml`; author name, headline, bio and social links are
in `config/_default/languages.en.toml`.

## Deployment

Every push to `main` triggers `.github/workflows/deploy.yml`, which builds
the site with Hugo and publishes it via the official GitHub Pages actions.
No deploy branch, no manual steps.

## Testing locally

`mise run serve` for a live preview. Run the regression test after every
change:

```
uv run scripts/check_site.py
```

It builds the site with drafts and checks every page in a headless browser
([agent-browser](https://github.com/vercel-labs/agent-browser)) at phone,
tablet and laptop widths: no page scrolls sideways, no content is missing, images and diagrams load,
links work, and the post list, home page, RSS, search and tags match the front
matter of each post. It runs locally only, not in GitHub Actions.

What a script can't judge, such as a confusing diagram, is covered by the
Claude Code skill at `.claude/skills/test-site/`: it runs the script and then
reviews screenshots. In a Claude Code session, ask it to "test the site".
