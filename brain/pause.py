"""Decide when a lane should stop taking jobs.

A flow failure is a broken selector or a step the page no longer matches.
Login failures, connect errors, and anything that happened after Post or
Share was clicked do not count: those need a person, or the video may
already be public.
"""

FLOW_MARKERS = (
    "flow:",
    "locator",
    "selector",
    "contenteditable",
    "who can see",
    "who can watch",
    "caption didn't stick",
    "caption did not stick",
)
# These mean "do not auto-repair", even if a marker is also present.
NOT_FLOW = (
    "not logged in",
    "lane unreachable",
    "clicked post",
    "clicked share",
    "finish processing",
    "could not be shared",
    "check the account",
)


def is_flow_failure(detail: str) -> bool:
    text = (detail or "").lower()
    if any(marker in text for marker in NOT_FLOW):
        return False
    return any(marker in text for marker in FLOW_MARKERS)


def should_pause(recent: list) -> bool:
    """recent is newest-first (status, detail) for terminal jobs on one lane."""
    streak = 0
    for status, detail in recent:
        if status == "done":
            break
        if status == "failed" and is_flow_failure(detail):
            streak += 1
            continue
        break
    return streak >= 2
