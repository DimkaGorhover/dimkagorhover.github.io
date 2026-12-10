#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.12"
# dependencies = ["pyyaml"]
# ///
"""Refresh data/projects.yaml with live GitHub metadata via `gh api graphql`.

Updates topics, stars, description, language, archived, stale, and id/url when
a repo was renamed or moved (GitHub resolves the old name). Never touches
categories (curated) — records the API can't resolve keep their old data.
Records with `gist: true` are gists (id is owner/gist-id), not repos.
"""

import json
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import yaml

BATCH = 50
ATTEMPTS = 3
WORKERS = 4
STALE_AFTER = timedelta(days=365)


def build_query(batch: list[dict]) -> str:
    parts = []
    for i, project in enumerate(batch):
        owner, name = project["id"].split("/", 1)
        if project.get("gist"):
            parts.append(
                f"r{i}: user(login: {json.dumps(owner)}) {{ gist(name: {json.dumps(name)}) {{"
                " description stargazerCount pushedAt files(limit: 1) { language { name } } } }"
            )
            continue
        parts.append(
            f"r{i}: repository(owner: {json.dumps(owner)}, name: {json.dumps(name)}) {{"
            " nameWithOwner description stargazerCount isArchived"
            " primaryLanguage { name }"
            " defaultBranchRef { target { ... on Commit { committedDate } } }"
            " latestRelease { publishedAt }"
            " repositoryTopics(first: 20) { nodes { topic { name } } } }"
        )
    return "query { " + " ".join(parts) + " }"


def last_activity(node: dict) -> str:
    """Newest of default-branch commit and latest release, as an ISO timestamp
    (empty when GitHub reports neither — an empty repo counts as stale)."""
    return max(
        ((node.get("defaultBranchRef") or {}).get("target") or {}).get("committedDate") or "",
        (node.get("latestRelease") or {}).get("publishedAt") or "",
    )


def gist_node(user: dict | None) -> dict | None:
    """Reshape a gist response into a repository node so merge() handles both:
    no topics, never archived, last push stands in for the last commit."""
    gist = (user or {}).get("gist")
    if gist is None:
        return None
    files = gist["files"] or [{}]
    return {
        "description": gist["description"],
        "stargazerCount": gist["stargazerCount"],
        "isArchived": False,
        "primaryLanguage": files[0].get("language"),
        "defaultBranchRef": {"target": {"committedDate": gist["pushedAt"]}},
        "repositoryTopics": {"nodes": []},
    }


def merge(record: dict, node: dict | None) -> bool:
    """Apply one GraphQL node onto a record. When the repo resolves, API values
    win: null description/language clears the field (spec: omitted when GitHub
    reports none). Only an unresolved repo (node is None) keeps old data.
    Fields listed in `generated` (written by add_project.py from an analysis)
    survive while GitHub's value is empty; a real GitHub value replaces them."""
    if node is None:
        return False
    if name := node.get("nameWithOwner"):  # gists have none
        record["id"] = name
        record["url"] = f"https://github.com/{name}"
    api = {
        "description": node.get("description"),
        "language": (node.get("primaryLanguage") or {}).get("name"),
        "topics": [t["topic"]["name"] for t in node["repositoryTopics"]["nodes"]],
    }
    generated = [f for f in record.pop("generated", []) if not api.get(f)]
    for field, value in api.items():
        if field in generated:
            continue
        if value or field == "topics":  # topics is always present, [] when empty
            record[field] = value
        else:
            record.pop(field, None)
    if generated:
        record["generated"] = generated
    record["stars"] = node["stargazerCount"]
    if node["isArchived"]:
        record["archived"] = True
    else:
        record.pop("archived", None)
    # ISO-8601 timestamps compare lexicographically; a bare cutoff date sorts
    # before any same-day timestamp, so "today minus a year" still counts fresh.
    if last_activity(node) < (date.today() - STALE_AFTER).isoformat():
        record["stale"] = True
    else:
        record.pop("stale", None)
    return True


def fatal_errors(payload: dict) -> list[dict]:
    """GraphQL errors other than per-alias NOT_FOUND (deleted repos) are fatal:
    auth, rate-limit, or transport problems must abort before anything is written."""
    return [e for e in (payload.get("errors") or []) if e.get("type") != "NOT_FOUND"]


def query_github(batch: list[dict]) -> dict:
    """One GraphQL call; raises RuntimeError when the response is unusable."""
    # gh exits non-zero when any alias 404s, but still returns partial data,
    # so the exit code alone can't distinguish "deleted repo" from "API down" —
    # classify via the errors array instead.
    try:
        proc = subprocess.run(
            ["gh", "api", "graphql", "-f", f"query={build_query(batch)}"],
            capture_output=True,
            text=True,
            timeout=60,
        )
    except subprocess.TimeoutExpired as e:
        raise RuntimeError("gh api graphql timed out") from e
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError as e:
        raise RuntimeError(
            f"gh api graphql produced no JSON (exit {proc.returncode}): {proc.stderr[:500]}"
        ) from e
    if fatal := fatal_errors(payload):
        raise RuntimeError(f"GraphQL errors: {fatal[:3]}")
    data = payload.get("data")
    if data is None:
        raise RuntimeError(f"no data in response (exit {proc.returncode}): {proc.stderr[:500]}")
    return data


def fetch(batch: list[dict]) -> dict:
    for attempt in range(1, ATTEMPTS + 1):
        try:
            data = query_github(batch)
            break
        except RuntimeError as e:
            if attempt == ATTEMPTS:
                sys.exit(f"aborting after {ATTEMPTS} attempts: {e}")
            print(f"retrying: {e}", file=sys.stderr)
            time.sleep(5 * attempt)
    for i, project in enumerate(batch):
        if project.get("gist"):
            data[f"r{i}"] = gist_node(data.get(f"r{i}"))
    return data


def main() -> None:
    path = Path(sys.argv[1] if len(sys.argv) > 1 else "data/projects.yaml")
    doc = yaml.safe_load(path.read_text())
    projects = doc["projects"]
    missing: list[str] = []
    batches = [projects[i : i + BATCH] for i in range(0, len(projects), BATCH)]
    with ThreadPoolExecutor(WORKERS) as pool:
        for n, (batch, data) in enumerate(zip(batches, pool.map(fetch, batches)), 1):
            for i, record in enumerate(batch):
                if not merge(record, data.get(f"r{i}")):
                    missing.append(record["id"])
            print(f"batch {n}/{len(batches)}", file=sys.stderr)
    projects.sort(key=lambda p: (-p["stars"], p["id"].lower()))
    doc["collected_at"] = date.today().isoformat()
    path.write_text(
        yaml.safe_dump(doc, allow_unicode=True, sort_keys=False, width=10_000)
    )
    print(f"updated {len(projects) - len(missing)}/{len(projects)} projects")
    if missing:
        print(f"not found on GitHub ({len(missing)}): {', '.join(missing)}")
    ids = Counter(p["id"].lower() for p in projects)
    if twice := [i for i, n in ids.items() if n > 1]:
        print(f"listed twice after a rename, remove one: {', '.join(twice)}")


if __name__ == "__main__":
    main()
