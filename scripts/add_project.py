#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.12"
# dependencies = ["pyyaml"]
# ///
"""Add one repo to data/projects.yaml with live GitHub metadata.

Usage: uv run scripts/add_project.py owner/repo "Category"... [--description D] [--tags a,b,c]
       uv run scripts/add_project.py https://gist.github.com/owner/id "Category"... [...]
       uv run scripts/add_project.py --set owner/repo [--description D] [--tags a,b,c]
       uv run scripts/add_project.py --missing

Categories must already exist in data/categories.yaml — the /awesome
shortcode iterates that list, so an unknown category renders nowhere.

--description/--tags fill a field only where GitHub has none, and list it in
the record's `generated` so refresh_projects.py keeps it until GitHub has a
real value. --set patches an existing record (backfill); --missing lists the
projects and sites that still lack a description or tags.
"""

import argparse
import re
import sys
from pathlib import Path

import yaml

from refresh_projects import fetch, merge

GIST = "https://gist.github.com/"
PROJECTS = Path("data/projects.yaml")
SITES = Path("data/sites.yaml")
# key order of the existing records, kept so diffs stay readable
ORDER = ["id", "url", "description", "stars", "topics", "categories", "language", "archived", "stale", "gist", "generated"]
TAG = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")


def apply_generated(record: dict, description: str | None, tags: list[str] | None) -> None:
    """Fill empty fields from the analysis; never replace a GitHub value."""
    generated = record.get("generated", [])
    for field, value in (("description", description), ("topics", tags)):
        if not value:
            continue
        if record.get(field) and field not in generated:
            print(f"kept GitHub {field} of {record['id']}", file=sys.stderr)
            continue
        record[field] = value
        generated = [*dict.fromkeys([*generated, field])]
    if generated:
        record["generated"] = generated


def parse_tags(raw: str | None) -> list[str] | None:
    if raw is None:
        return None
    tags = [t.strip() for t in raw.split(",") if t.strip()]
    if bad := [t for t in tags if not TAG.fullmatch(t)]:
        sys.exit(f"tags must be lowercase kebab-case: {bad}")
    return tags


def find(doc: dict, repo_id: str) -> dict | None:
    return next((p for p in doc["projects"] if p["id"].lower() == repo_id.lower()), None)


def missing() -> None:
    for path, key in ((PROJECTS, "projects"), (SITES, "sites")):
        for p in yaml.safe_load(path.read_text())[key]:
            if gaps := [f for f in ("description", "topics") if not p.get(f)]:
                print(f"{key}\t{p['id']}\t{p['url']}\t{','.join(gaps)}")


def main() -> None:
    ap = argparse.ArgumentParser(usage=__doc__)
    ap.add_argument("repo", nargs="?")
    ap.add_argument("categories", nargs="*")
    ap.add_argument("--description")
    ap.add_argument("--tags", help="comma-separated, lowercase kebab-case")
    ap.add_argument("--set", action="store_true", help="patch an existing record")
    ap.add_argument("--missing", action="store_true", help="list records lacking description/tags")
    args = ap.parse_args()
    if args.missing:
        return missing()
    if not args.repo or "/" not in args.repo or bool(args.categories) == args.set:
        sys.exit(__doc__)
    description = " ".join(args.description.split()) if args.description else None
    tags = parse_tags(args.tags)
    gist = args.repo.startswith(GIST)
    repo_id = args.repo.removeprefix(GIST).removeprefix("https://github.com/").strip("/")

    # shortcut: unlocked read-append-write — concurrent runs silently drop a
    # record. Run one at a time; add flock if this ever needs to be parallel.
    doc = yaml.safe_load(PROJECTS.read_text())
    existing = find(doc, repo_id)

    if args.set:
        if not existing:
            sys.exit(f"{repo_id} is not in {PROJECTS}")
        if not (description or tags):
            sys.exit("--set needs --description and/or --tags")
        apply_generated(existing, description, tags)
        i = doc["projects"].index(existing)
        doc["projects"][i] = {k: existing[k] for k in ORDER if k in existing}
        PROJECTS.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False, width=10_000))
        print(f"updated {existing['id']}: generated {existing.get('generated', [])}")
        return

    if existing:
        sys.exit(f"{existing['id']} is already listed under {existing['categories']}")
    known = yaml.safe_load(Path("data/categories.yaml").read_text())["categories"]
    if unknown := [c for c in args.categories if c not in known]:
        sys.exit(f"unknown categories {unknown}; pick from data/categories.yaml or add them there first")

    record = {
        "id": repo_id,
        "url": f"{GIST if gist else 'https://github.com/'}{repo_id}",
        "categories": args.categories,
    }
    if gist:
        record["gist"] = True
    if not merge(record, fetch([record]).get("r0")):
        sys.exit(f"{repo_id} not found on GitHub")
    if existing := find(doc, record["id"]):  # repo_id was an old name
        sys.exit(f"{repo_id} is now {record['id']}, already listed under {existing['categories']}")
    apply_generated(record, description, tags)

    doc["projects"].append({k: record[k] for k in ORDER if k in record})
    doc["projects"].sort(key=lambda p: (-p["stars"], p["id"].lower()))
    PROJECTS.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False, width=10_000))
    print(f"added {record['id']} ({record['stars']} stars) to {args.categories}")
    if gaps := [f for f in ("description", "topics") if not record.get(f)]:
        print(f"still missing {gaps}: analyze the repo and run --set", file=sys.stderr)


if __name__ == "__main__":
    main()
