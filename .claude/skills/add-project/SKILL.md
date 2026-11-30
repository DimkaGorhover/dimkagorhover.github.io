---
name: add-project
description: Use when asked to add a repo, gist, star, website or project to the projects catalog, data/projects.yaml, data/sites.yaml or the /awesome page, or to backfill missing descriptions or tags there.
---

# Add a project

`scripts/add_project.py` appends one repo to `data/projects.yaml`, filling
description, stars, topics, language and archived from GitHub, then re-sorts
the file. A gist works too: pass its full `https://gist.github.com/owner/id`
URL instead of `owner/repo` (stored with `gist: true`). A plain website (not
on GitHub) skips the script and is hand-edited into `data/sites.yaml`.

**No entry ships without a description and tags.** When GitHub (or the user)
doesn't supply one, the project must be read and analyzed (step 2) and the
missing field generated. Never invent a description from the repo name alone.

Prereq: `gh auth status` must be logged in.

## 1. Pick categories

Categories must already exist in `data/categories.yaml` — `/awesome` renders
by iterating that list, so an unknown category makes the project invisible.
Read the file and pick one or more that fit; `Other Stars` is the catch-all.

A genuinely new category goes into `data/categories.yaml` first (keep the list
alphabetical, `Other Stars` stays last).

## 2. Find what's missing, analyze it

Check GitHub first — it decides which fields need analysis:

```bash
gh repo view <owner/repo> --json description,repositoryTopics   # repo
gh api gists/<gist-id> --jq .description                         # gist (never has topics)
```

A field is missing when it's empty. Only missing fields are generated; a real
GitHub value is never replaced. If the user already gave a description or
tags, use theirs for the missing fields and analyze only what's still empty.
A website always needs both, unless the user gave them.

For each missing field, spawn a **`sonnet`** subagent (one per project; for
several projects, dispatch them in one message so they run in parallel) with:

> Analyze `<url>` and return only JSON `{"description": "...", "tags": [...]}`.
> Read, without cloning:
> - repo: `gh api repos/<owner/repo>/readme --jq .content | base64 -d`, the root
>   tree `gh api repos/<owner/repo>/contents --jq '.[].name'`, and the
>   manifest if present (package.json, go.mod, Cargo.toml, pyproject.toml,
>   pom.xml, build.gradle*, Chart.yaml, Dockerfile) via
>   `gh api repos/<owner/repo>/contents/<file> --jq .content | base64 -d`.
> - gist: `gh api gists/<id> --jq '.files[] | .filename, .content'`.
> - website: WebFetch the URL, plus its /about or docs page if the home page
>   is thin. If WebFetch returns nothing useful (JS-only page), use the
>   headless browser (`agent-browser`, as the `test-site` skill does).
>
> Rules:
> - description: one factual sentence in English, at most 120 characters, says
>   what it is and what it does. No marketing words, no emoji, no "A/An"
>   filler like "A tool that…" when a noun phrase works.
> - tags: 3–6 lowercase kebab-case tags in GitHub-topic style. Prefer tags
>   already used in data/projects.yaml (`kubernetes`, not `k8s`); check with
>   `grep -c '^  - <tag>$' data/projects.yaml`. Don't repeat the category name.
> - If the sources don't say what the project does, say so instead of guessing.

Read the result before using it: an empty or guessed answer stops here and
goes back to the user.

## 3. Write it — delegate to a cheap subagent

The write is mechanical — spawn one subagent with the cheapest fast model your
harness offers (`haiku` on Claude Code, `luna` on Codex). Only run it yourself
if your harness has no subagents. The subagent gets exactly one instruction:

> From the repo root run
> `uv run scripts/add_project.py <owner/repo> "<Category>"... [--description "<text>"] [--tags "a,b,c"]`
> Report its combined stdout and stderr verbatim, plus the exit status. Run
> only that command — do not edit any file by hand.

Pass `--description`/`--tags` only for the fields step 2 generated (or the
user gave). The script writes them only where GitHub is empty and lists them
under `generated:` on the record, so `refresh-projects` keeps them until
GitHub has a real value. A stderr line `still missing [...]` means step 2 was
skipped — go back and do it, then fill it with `--set` (see Backfill).

Adding several projects? Run the writes strictly one at a time, waiting for
each to finish before starting the next. The script does read-modify-write
over the whole file with no locking, so concurrent runs silently drop records:
the slower writer overwrites the faster one's record and nothing fails.

The script refuses duplicates, unknown categories, non-kebab tags and repos
GitHub can't resolve. Those messages go to stderr with a non-zero exit — relay
whichever one comes back instead of working around it.

**Website:** append to `data/sites.yaml` by hand: `id` (the domain), `url`,
`description`, `topics` (the tags) and `categories`. No `generated` marker —
sites are never refreshed.

## 4. Verify

- `git diff data/projects.yaml` — expect exactly one added record, plus the
  reordering that the star-sort implies. If step 1 introduced a new category,
  `data/categories.yaml` changes too; nothing else should.
- The new record has a non-empty `description` and `topics`.
- Run the `test-site` skill and check `/awesome` shows the new entry under
  each category you picked, with its tags.

Star counts of everything else go stale on their own — that is the
`refresh-projects` skill's job, not this one.

## Backfill mode

When asked to backfill (or fill missing descriptions/tags in the catalog):

1. `uv run scripts/add_project.py --missing` lists every project and site
   lacking a field: `kind  id  url  missing-fields`, tab-separated.
2. Take the next **20** rows. Analyze them as in step 2: one `sonnet` subagent
   per row, all dispatched in one message. Ask each only for the missing
   fields.
3. Write results one at a time (one `haiku` subagent running them in
   sequence, or yourself):
   `uv run scripts/add_project.py --set <owner/repo> [--description "..."] [--tags "a,b"]`.
   Sites: hand-edit `data/sites.yaml`.
4. Run the `test-site` skill, show the user the batch's diff, and pause for a
   go-ahead before the next batch. Filled records drop off `--missing`, so a
   stopped run resumes by starting again at 1.
