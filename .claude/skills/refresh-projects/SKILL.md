---
name: refresh-projects
description: Use when asked to refresh, update or re-fetch the starred projects data (stars, topics, descriptions, archived and stale flags) in data/projects.yaml for the /awesome page.
---

# Refresh projects stars

`scripts/refresh_projects.py` pulls live GitHub metadata (stars, topics,
description, language, archived, stale) into `data/projects.yaml`, and follows
renamed repos (`id` and `url`). Curated `categories` are never touched. Records with `gist: true` are fetched as
gists (stars, description, first file's language, stale from last push). Fields listed under a record's `generated:`
(written by the `add-project` skill from an analysis) are kept while GitHub's
value is empty; a real GitHub value replaces them and leaves the list.

Two health flags, both written as `true` or omitted, both rendered as markers
on `/awesome`:

- `archived: true` — GitHub reports `isArchived`.
- `stale: true` — no default-branch commit and no release in the last 365
  days (`STALE_AFTER` in the script). Recomputed every run, so a revived repo
  loses the flag.

Preflight: `gh auth status` must exit 0.

## 1. Refresh

```bash
mise run refresh-projects
```

~1500 projects, 50 per GraphQL call, 4 calls at a time. Takes a minute or two.
Failed calls are retried; if one keeps failing, the script exits non-zero and
writes nothing, so just run it again.

## 2. Verify

- `git diff --stat data/projects.yaml` — expect one changed file, star counts
  and `collected_at` moved, plus `archived`/`stale` lines appearing and
  disappearing.
- `grep -c '^  stale: true' data/projects.yaml` — sanity-check the count; a
  jump to nearly every project means the query broke, not the ecosystem.
- Report any `not found on GitHub` ids the script printed; they keep their
  old data and may need removing from the catalog. Remove one record of any
  pair it reports as `listed twice after a rename`.
- Run the `test-site` skill (the `/awesome` page renders from this data).
