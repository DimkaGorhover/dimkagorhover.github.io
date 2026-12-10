import json
import subprocess
from datetime import date, timedelta

import pytest

import refresh_projects
from refresh_projects import build_query, fatal_errors, fetch, gist_node, merge

TODAY = date.today().isoformat()
TWO_YEARS_AGO = (date.today() - timedelta(days=730)).isoformat()

NODE = {
    "description": "Fast OLAP database",
    "stargazerCount": 42123,
    "isArchived": False,
    "primaryLanguage": {"name": "C++"},
    "defaultBranchRef": {"target": {"committedDate": f"{TODAY}T09:00:00Z"}},
    "latestRelease": {"publishedAt": f"{TWO_YEARS_AGO}T09:00:00Z"},
    "repositoryTopics": {
        "nodes": [{"topic": {"name": "olap"}}, {"topic": {"name": "sql"}}]
    },
}


def make_record():
    return {
        "id": "ClickHouse/ClickHouse",
        "url": "https://github.com/ClickHouse/ClickHouse",
        "description": "old rounded description",
        "stars": 42100,
        "topics": [],
        "categories": ["OLAP"],
    }


def test_merge_applies_api_fields():
    record = make_record()
    assert merge(record, NODE) is True
    assert record["stars"] == 42123
    assert record["topics"] == ["olap", "sql"]
    assert record["description"] == "Fast OLAP database"
    assert record["language"] == "C++"
    assert "archived" not in record
    assert record["categories"] == ["OLAP"]  # curation is never touched


def test_merge_follows_rename():
    record = make_record()
    merge(record, {**NODE, "nameWithOwner": "NewOrg/ClickHouse"})
    assert record["id"] == "NewOrg/ClickHouse"
    assert record["url"] == "https://github.com/NewOrg/ClickHouse"


def test_merge_sets_and_clears_archived():
    record = make_record()
    merge(record, {**NODE, "isArchived": True})
    assert record["archived"] is True
    merge(record, NODE)
    assert "archived" not in record


def test_merge_sets_and_clears_stale():
    record = make_record()
    old = f"{TWO_YEARS_AGO}T09:00:00Z"
    # no commit and no release for a year, whichever is newer decides
    merge(record, {**NODE, "defaultBranchRef": {"target": {"committedDate": old}}})
    assert record["stale"] is True
    # a fresh release alone keeps it out of stale
    fresh_release = {"publishedAt": f"{TODAY}T09:00:00Z"}
    merge(record, {**NODE, "defaultBranchRef": {"target": {"committedDate": old}},
                   "latestRelease": fresh_release})
    assert "stale" not in record
    # empty repo: no default branch, no release
    merge(record, {**NODE, "defaultBranchRef": None, "latestRelease": None})
    assert record["stale"] is True


def test_merge_keeps_old_data_when_node_missing():
    record = make_record()
    assert merge(record, None) is False
    assert record["stars"] == 42100
    assert record["description"] == "old rounded description"


def test_merge_clears_fields_github_reports_empty():
    # spec: when the repo resolves, API values win — nulls clear the field
    record = make_record()
    record["language"] = "C++"
    merge(record, {**NODE, "description": None, "primaryLanguage": None})
    assert "description" not in record
    assert "language" not in record


def test_merge_keeps_generated_until_github_has_a_value():
    record = {**make_record(), "description": "generated desc",
              "topics": ["gen-tag"], "generated": ["description", "topics"]}
    empty = {**NODE, "description": None, "repositoryTopics": {"nodes": []}}
    merge(record, empty)
    assert record["description"] == "generated desc"
    assert record["topics"] == ["gen-tag"]
    assert record["generated"] == ["description", "topics"]
    # GitHub now has a real description: it wins and leaves the marker
    merge(record, {**empty, "description": "Fast OLAP database"})
    assert record["description"] == "Fast OLAP database"
    assert record["generated"] == ["topics"]
    merge(record, NODE)
    assert record["topics"] == ["olap", "sql"]
    assert "generated" not in record


def test_fatal_errors_ignores_not_found_only():
    payload = {
        "errors": [
            {"type": "NOT_FOUND", "message": "Could not resolve r3"},
            {"type": "RATE_LIMITED", "message": "API rate limit exceeded"},
        ]
    }
    assert [e["type"] for e in fatal_errors(payload)] == ["RATE_LIMITED"]
    assert fatal_errors({"data": {}}) == []


def test_build_query_aliases_and_escapes():
    query = build_query([{"id": "a/b"}, {"id": 'we"ird/repo.name'}])
    assert 'r0: repository(owner: "a", name: "b")' in query
    assert json.dumps('we"ird') in query
    assert "repositoryTopics(first: 20)" in query
    assert "nameWithOwner" in query


def test_gist_query_and_merge():
    gist = {"id": "karpathy/abc", "gist": True, "categories": ["Education"]}
    assert 'r0: user(login: "karpathy") { gist(name: "abc")' in build_query([gist])
    node = gist_node({"gist": {
        "description": "llm-wiki", "stargazerCount": 7,
        "pushedAt": f"{TWO_YEARS_AGO}T09:00:00Z",
        "files": [{"language": {"name": "Markdown"}}],
    }})
    assert merge(gist, node) is True
    assert (gist["stars"], gist["language"], gist["topics"]) == (7, "Markdown", [])
    assert gist["stale"] is True and "archived" not in gist
    assert gist_node({"gist": None}) is None and gist_node(None) is None


def test_fetch_retries_then_gives_up(monkeypatch):
    ok = subprocess.CompletedProcess([], 0, '{"data": {"r0": null}}', "")
    bad = subprocess.CompletedProcess([], 1, "<html>502</html>", "HTTP 502")
    replies = []

    def run(*args, **kwargs):
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(refresh_projects.subprocess, "run", run)
    monkeypatch.setattr(refresh_projects.time, "sleep", lambda _: None)

    replies[:] = [bad, subprocess.TimeoutExpired("gh", 60), ok]
    assert fetch([{"id": "a/b"}]) == {"r0": None}
    replies[:] = [bad, bad, bad]
    with pytest.raises(SystemExit):
        fetch([{"id": "a/b"}])
