#!/usr/bin/env python3
"""Keep the Humans GitHub project board in sync with both issue repos.

Makes only clear-cut fixes: closed issues go to Done (or Won't do), and open
issues missing from the board are added with no status. Everything that needs
a human goes into a markdown report. Needs `gh` with a token that can write
the org project and comment on issues in both repos.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from datetime import datetime, timedelta, timezone

ORG = "nobodies-collective"
PROJECT = 1
REPOS = ("nobodies-collective/Humans", "peterdrier/Humans")
# Recurring report issues are logs, not backlog work.
SKIP_TITLES = re.compile(r"^(Triage —|Localization coverage sweep)")
MERGED_PR_WINDOW = timedelta(days=14)
MARKER = "<!-- board-tidy:asked:{} -->"

ITEMS_QUERY = """
query($endCursor: String) {
  organization(login: "%s") {
    projectV2(number: %d) {
      id
      field(name: "Status") {
        ... on ProjectV2SingleSelectField { id options { id name } }
      }
      items(first: 100, after: $endCursor) {
        pageInfo { hasNextPage endCursor }
        nodes {
          id
          isArchived
          status: fieldValueByName(name: "Status") {
            ... on ProjectV2ItemFieldSingleSelectValue { name }
          }
          content {
            ... on Issue {
              number title state stateReason url
              repository { nameWithOwner }
              assignees(first: 1) { totalCount }
              comments(last: 50) { nodes { body } }
              timelineItems(itemTypes: [CROSS_REFERENCED_EVENT], last: 20) {
                nodes {
                  ... on CrossReferencedEvent {
                    willCloseTarget
                    source {
                      ... on PullRequest { number url mergedAt repository { nameWithOwner } }
                    }
                  }
                }
              }
            }
          }
        }
      }
    }
  }
}
""" % (ORG, PROJECT)


def gh(*args: str) -> str:
    return subprocess.check_output(["gh", *args], text=True, encoding="utf-8")


def load_board() -> tuple[dict, list[dict]]:
    out = gh("api", "graphql", "--paginate", "--slurp", "-f", f"query={ITEMS_QUERY}")
    pages = [p["data"]["organization"]["projectV2"] for p in json.loads(out)]
    items = [i for p in pages for i in p["items"]["nodes"] if i["content"]]
    return pages[0], items


def load_open_issues() -> list[dict]:
    issues = []
    for repo in REPOS:
        out = gh("issue", "list", "-R", repo, "--state", "open", "--limit", "5000",
                 "--json", "id,number,title,url")
        issues += [dict(i, repo=repo) for i in json.loads(out)]
    return issues


def plan(items: list[dict], open_issues: list[dict], now: datetime) -> dict:
    """Decide every action and finding. Pure, so the tests can drive it."""
    on_board = {(i["content"]["repository"]["nameWithOwner"], i["content"]["number"])
                for i in items}
    result = {"set_status": [], "add": [], "ask": [],
              "no_status": [], "unassigned": []}

    for item in items:
        if item["isArchived"]:
            continue
        issue = item["content"]
        status = (item["status"] or {}).get("name")
        if issue["state"] == "CLOSED":
            target = "Won't do" if issue["stateReason"] == "NOT_PLANNED" else "Done"
            if status not in ("Done", "Won't do"):
                result["set_status"].append((item, target))
            continue
        if status is None:
            result["no_status"].append(item)
        elif status in ("Ready", "In progress") and not issue["assignees"]["totalCount"]:
            result["unassigned"].append(item)
        comments = "\n".join(c["body"] for c in issue["comments"]["nodes"])
        # A closing PR closes the issue itself once it reaches the issue's repo; no need to ask.
        prs = [e["source"] for e in issue["timelineItems"]["nodes"]
               if e and not e.get("willCloseTarget") and (e.get("source") or {}).get("mergedAt")
               and now - parse_time(e["source"]["mergedAt"]) <= MERGED_PR_WINDOW
               and MARKER.format(e["source"]["url"]) not in comments]
        if prs:
            result["ask"].append((item, prs))

    result["add"] = [i for i in open_issues
                     if (i["repo"], i["number"]) not in on_board
                     and not SKIP_TITLES.match(i["title"])]
    return result


def parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def apply(project: dict, actions: dict) -> None:
    options = {o["name"]: o["id"] for o in project["field"]["options"]}
    for item, target in actions["set_status"]:
        gh("project", "item-edit", "--project-id", project["id"], "--id", item["id"],
           "--field-id", project["field"]["id"], "--single-select-option-id", options[target])
    for issue in actions["add"]:
        gh("project", "item-add", str(PROJECT), "--owner", ORG, "--url", issue["url"])
    for item, prs in actions["ask"]:
        issue = item["content"]
        body = ("These merged PRs mention this issue: " + ", ".join(pr_ref(p) for p in prs)
                + ".\nIs this issue done? If yes, please close it."
                " If not, a short note on what is left helps.\n\n"
                + "".join(MARKER.format(p["url"]) for p in prs))
        gh("issue", "comment", str(issue["number"]),
           "-R", issue["repository"]["nameWithOwner"], "--body", body)


def pr_ref(pr: dict) -> str:
    return f"{pr['repository']['nameWithOwner']}#{pr['number']}"


def link(issue: dict) -> str:
    repo = issue.get("repo") or issue["repository"]["nameWithOwner"]
    return f"[{repo}#{issue['number']}]({issue['url']}) {issue['title']}"


def report(actions: dict, dry_run: bool) -> str:
    verb = "Would" if dry_run else "Did"
    lines = [f"# Board tidy{' (dry run)' if dry_run else ''}", ""]

    def section(title: str, rows: list[str]) -> None:
        lines.append(f"## {title} ({len(rows)})")
        lines.extend(f"- {r}" for r in rows) if rows else lines.append("Nothing.")
        lines.append("")

    section(f"{verb} move closed issues",
            [f"{link(i['content'])} → {t}" for i, t in actions["set_status"]])
    section(f"{verb} add open issues to the board", [link(i) for i in actions["add"]])
    section(f"{verb} ask if done (a PR that mentions it merged)",
            [f"{link(i['content'])} ← {', '.join(pr_ref(p) for p in prs)}"
             for i, prs in actions["ask"]])
    section("Needs a status", [link(i["content"]) for i in actions["no_status"]])
    section("Ready or In progress with no assignee",
            [link(i["content"]) for i in actions["unassigned"]])
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="report only, change nothing")
    args = parser.parse_args()

    project, items = load_board()
    actions = plan(items, load_open_issues(), datetime.now(timezone.utc))
    if not args.dry_run:
        apply(project, actions)
    print(report(actions, args.dry_run))


if __name__ == "__main__":
    main()
