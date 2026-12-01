"""Load and check the browser-lane flow files.

A repair may change selector, text, or name on an existing step. It may not
add steps, change actions, or touch any other file. The live upload path
reads selectors from the flow file and falls back to the strings baked into
the lane if a step is missing.
"""
import json
import re
from pathlib import Path

ALLOWED_KEYS = {"id", "action", "selector", "text", "name", "url", "final", "optional"}
STRING_KEYS = ("selector", "text", "name", "url")


def load_flow(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"version": 1, "steps": []}
    if not isinstance(data, dict) or not isinstance(data.get("steps"), list):
        return {"version": 1, "steps": []}
    return data


def step_map(flow: dict) -> dict:
    out = {}
    for step in flow.get("steps") or []:
        if isinstance(step, dict) and isinstance(step.get("id"), str):
            out[step["id"]] = step
    return out


def selector(flow: dict, step_id: str, default: str) -> str:
    found = step_map(flow).get(step_id) or {}
    value = found.get("selector")
    return value if isinstance(value, str) and value.strip() else default


def text_of(flow: dict, step_id: str, default: str) -> str:
    found = step_map(flow).get(step_id) or {}
    value = found.get("text")
    return value if isinstance(value, str) and value.strip() else default


def _bad_string(value: str) -> bool:
    if len(value) > 500:
        return True
    # No newlines, no shell, and no regex quantifiers a model could use for a ReDoS.
    if any(ch in value for ch in ("\n", "\r", "`", "\x00", "*", "+", "{", "}")):
        return True
    lowered = value.lower()
    if "app.py" in lowered or "../" in value or "$(" in value:
        return True
    return False


def validate_flow_patch(base: dict, patched: dict) -> tuple:
    """Return (ok, reason). patched must be the same steps with safer edits only."""
    if not isinstance(patched, dict):
        return False, "patch is not an object"
    base_steps = [s for s in (base.get("steps") or []) if isinstance(s, dict) and s.get("id")]
    new_steps = patched.get("steps")
    if not isinstance(new_steps, list):
        return False, "patch has no steps list"
    if [s.get("id") for s in base_steps] != [s.get("id") if isinstance(s, dict) else None for s in new_steps]:
        return False, "step ids must stay the same and in the same order"
    for old, new in zip(base_steps, new_steps):
        if not isinstance(new, dict):
            return False, "a step is not an object"
        extra = set(new) - ALLOWED_KEYS
        if extra:
            return False, "step has forbidden keys: " + ",".join(sorted(extra))
        if new.get("action") != old.get("action"):
            return False, f"action for {old.get('id')} must stay {old.get('action')}"
        if bool(new.get("final")) != bool(old.get("final")):
            return False, f"final flag for {old.get('id')} must stay"
        for key in STRING_KEYS:
            if key in new and not isinstance(new[key], str):
                return False, f"{key} on {old.get('id')} must be a string"
            if isinstance(new.get(key), str) and _bad_string(new[key]):
                return False, f"{key} on {old.get('id')} is not a selector"
        if old.get("id") == "visibility_label" and isinstance(new.get("text"), str):
            try:
                re.compile("^(?:" + new["text"] + ")$")
            except re.error:
                return False, "text on visibility_label is not a usable pattern"
    return True, "ok"
