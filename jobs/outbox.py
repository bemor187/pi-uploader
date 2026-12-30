"""Read and write collector outbox files. Never serves workspace secrets."""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

LEAD_FIELDS = (
    "id", "title", "company", "location", "salary", "url", "platform",
    "category", "description", "source", "kw", "closed", "criteria",
    "location_bucket", "title_keyword_match", "skill_crossover",
    "crossover_pending", "review_findings", "source_email_id",
)

SECRET_KEY = re.compile(
    r"(password|passwd|secret|token|credential|authorization|api[_-]?key|"
    r"refresh|app[_-]?password|client_secret|resume|standard_answers)",
    re.I,
)

FORBIDDEN_NAMES = {
    "master_resume.md",
    "standard_answers.json",
    "application_log.csv",
    "processed_alerts.json",
    "jobcollector.env",
    "uploader.env",
}


def atomic_write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)


def load_json(path, default=None):
    path = Path(path)
    if not path.exists():
        return default
    with path.open(encoding="utf-8") as f:
        return json.load(f)


def sanitize_lead(card):
    """Keep public job-card fields. Drop anything that looks like a secret."""
    if not isinstance(card, dict):
        return None
    out = {}
    for key, value in card.items():
        if SECRET_KEY.search(str(key)):
            continue
        if key in LEAD_FIELDS or key in ("id", "title", "company", "url"):
            out[key] = value
    if not out.get("id"):
        return None
    out["id"] = str(out["id"])
    return out


def leads_index_path(outbox):
    return Path(outbox) / "leads.json"


def runs_dir(outbox):
    return Path(outbox) / "runs"


def load_leads(outbox):
    data = load_json(leads_index_path(outbox), {"leads": {}})
    leads = data.get("leads") if isinstance(data, dict) else None
    return leads if isinstance(leads, dict) else {}


def merge_leads(outbox, cards, run_id, now=None):
    """Insert new leads. Existing ids keep their first_seen."""
    now = time.time() if now is None else now
    index = load_leads(outbox)
    added = 0
    for raw in cards or []:
        lead = sanitize_lead(raw)
        if not lead:
            continue
        prev = index.get(lead["id"])
        if prev:
            first_seen = prev.get("first_seen", now)
            lead_record = dict(prev)
            lead_record.update(lead)
            lead_record["first_seen"] = first_seen
            lead_record["last_seen"] = now
            lead_record["last_run"] = run_id
            index[lead["id"]] = lead_record
        else:
            record = dict(lead)
            record["first_seen"] = now
            record["last_seen"] = now
            record["first_run"] = run_id
            record["last_run"] = run_id
            index[lead["id"]] = record
            added += 1
    atomic_write(leads_index_path(outbox), {"leads": index})
    return added


def parse_since(value):
    if value is None or value == "":
        return None
    text = str(value).strip()
    try:
        return float(text)
    except ValueError:
        pass
    # ISO-8601, with or without timezone.
    from datetime import datetime
    iso = text.replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(iso).timestamp()
    except ValueError as e:
        raise ValueError("since must be epoch seconds or ISO-8601") from e


def list_leads(outbox, since=None):
    cutoff = parse_since(since) if since not in (None, "") else None
    rows = []
    for lead in load_leads(outbox).values():
        seen = lead.get("first_seen") or 0
        if cutoff is not None and seen < cutoff:
            continue
        rows.append(lead)
    rows.sort(key=lambda r: r.get("first_seen") or 0, reverse=True)
    return rows


def get_lead(outbox, lead_id):
    return load_leads(outbox).get(str(lead_id))


def write_run(outbox, summary):
    run_id = summary["id"]
    dest = runs_dir(outbox) / run_id
    dest.mkdir(parents=True, exist_ok=True)
    atomic_write(dest / "summary.json", summary)
    return dest


def list_runs(outbox, limit=20):
    root = runs_dir(outbox)
    if not root.is_dir():
        return []
    rows = []
    for path in sorted(root.iterdir(), reverse=True):
        summary = path / "summary.json"
        if not summary.is_file():
            continue
        data = load_json(summary, {})
        if isinstance(data, dict):
            rows.append(public_run(data))
        if len(rows) >= limit:
            break
    return rows


def public_run(summary):
    """Run metadata only: no email bodies, credentials, or workspace files."""
    steps = []
    for step in summary.get("steps") or []:
        if not isinstance(step, dict):
            continue
        steps.append({
            "name": step.get("name"),
            "status": step.get("status"),
            "exit_code": step.get("exit_code"),
            "detail": step.get("detail") or "",
        })
    return {
        "id": summary.get("id"),
        "started_at": summary.get("started_at"),
        "finished_at": summary.get("finished_at"),
        "status": summary.get("status"),
        "new_leads": summary.get("new_leads", 0),
        "steps": steps,
    }


def is_forbidden_path(path):
    name = Path(path).name
    return name in FORBIDDEN_NAMES or bool(SECRET_KEY.search(name))
