#!/usr/bin/env python3
"""Board-tidy decisions on fixture data; no network."""

import importlib.util
from datetime import datetime, timezone
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location(
    "board_tidy", Path(__file__).with_name("board-tidy.py"))
tidy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tidy)

NOW = datetime(2026, 12, 14, tzinfo=timezone.utc)
REPO = "peterdrier/Humans"


def pr(number, merged, closes=False):
    return {"willCloseTarget": closes, "source": {
        "number": number, "url": f"pr{number}", "mergedAt": merged,
        "repository": {"nameWithOwner": REPO}}}


def item(number, status=None, state="OPEN", reason=None, assignees=0, prs=(), comments=()):
    return {
        "id": f"item{number}", "isArchived": False,
        "status": {"name": status} if status else None,
        "content": {
            "number": number, "title": f"Issue {number}", "url": f"u{number}",
            "state": state, "stateReason": reason,
            "repository": {"nameWithOwner": REPO},
            "assignees": {"totalCount": assignees},
            "comments": {"nodes": [{"body": b} for b in comments]},
            "timelineItems": {"nodes": list(prs)},
        },
    }


def issue(number, title="Real work"):
    return {"number": number, "title": title, "url": f"u{number}", "repo": REPO}


class PlanTests(unittest.TestCase):
    def test_plan_closedIssues_moveToDoneOrWontDo(self):
        actions = tidy.plan([item(1, "In progress", "CLOSED", "COMPLETED"),
                             item(2, "Idea", "CLOSED", "NOT_PLANNED"),
                             item(3, "Done", "CLOSED", "COMPLETED")], [], NOW)
        self.assertEqual([(i["id"], t) for i, t in actions["set_status"]],
                         [("item1", "Done"), ("item2", "Won't do")])

    def test_plan_missingIssues_addedExceptReports(self):
        actions = tidy.plan([item(1, "Idea")],
                            [issue(1), issue(2), issue(3, "Triage — 2026-12-13 (production)")], NOW)
        self.assertEqual([i["number"] for i in actions["add"]], [2])

    def test_plan_recentMentioningPrs_askedOncePerIssue(self):
        recent, old = "2026-12-10T00:00:00Z", "2026-10-01T00:00:00Z"
        actions = tidy.plan([
            item(1, "Ready", prs=[pr(10, recent), pr(11, recent), pr(12, old), pr(13, recent, closes=True)]),
            item(2, "Ready", prs=[pr(14, recent)], comments=[tidy.MARKER.format("pr14")]),
            item(3, "Ready", prs=[pr(15, None)]),
        ], [], NOW)
        self.assertEqual([(i["id"], [p["number"] for p in prs]) for i, prs in actions["ask"]],
                         [("item1", [10, 11])])

    def test_plan_openIssues_flagMissingStatusAndAssignee(self):
        actions = tidy.plan([item(1), item(2, "In progress"), item(3, "Idea"),
                             item(4, "Ready", assignees=1)], [], NOW)
        self.assertEqual([i["id"] for i in actions["no_status"]], ["item1"])
        self.assertEqual([i["id"] for i in actions["unassigned"]], ["item2"])


if __name__ == "__main__":
    unittest.main()
