#!/usr/bin/env python3
"""Collect job leads with jobkit's read-only tools. Never applies or scores."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

# Allow `python3 -m jobs.runner` with PYTHONPATH=/opt/jobcollector.
if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from jobs import gmail_intake, outbox, paths  # noqa: E402


class RunnerError(Exception):
    pass


def utcnow():
    return datetime.now(timezone.utc)


def run_id_now(now=None):
    now = now or utcnow()
    return now.strftime("%Y-%m-%d_%H%M%S")


def file_digest(path):
    path = Path(path)
    if not path.exists():
        return None
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def snapshot_owned(workspace):
    workspace = Path(workspace)
    snap = {}
    for rel in paths.OWNED_BY_MAIN_BOT:
        snap[rel] = file_digest(workspace / rel)
    return snap


def assert_owned_untouched(workspace, before):
    after = snapshot_owned(workspace)
    changed = [rel for rel in paths.OWNED_BY_MAIN_BOT if before.get(rel) != after.get(rel)]
    if changed:
        raise RunnerError("collector wrote files owned by the main bot: " + ", ".join(changed))


def find_tool(name, workspace=None, jobkit=None):
    if name in paths.FORBIDDEN_TOOLS:
        raise RunnerError("refusing to run " + name)
    workspace = Path(workspace or os.environ.get("JOBBOT_ROOT") or paths.WORKSPACE)
    jobkit = Path(jobkit or os.environ.get("JOBKIT_DIR") or paths.JOBKIT)
    installed = workspace / "tools" / name
    if installed.is_file():
        return installed
    rel = paths.TOOL_PATHS.get(name)
    if not rel:
        raise RunnerError("unknown tool " + name)
    candidate = jobkit / "skills" / rel
    if candidate.is_file():
        return candidate
    raise RunnerError("missing jobkit tool " + name)


def python_bin():
    return os.environ.get("JOBCOLLECTOR_PYTHON", sys.executable)


class Lock:
    def __init__(self, path):
        self.path = Path(path)
        self.fd = None

    def acquire(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.fd = open(self.path, "a+")
        try:
            fcntl.flock(self.fd.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.fd.close()
            self.fd = None
            return False
        self.fd.seek(0)
        self.fd.truncate()
        self.fd.write(str(os.getpid()))
        self.fd.flush()
        return True

    def release(self):
        if self.fd is None:
            return
        try:
            fcntl.flock(self.fd.fileno(), fcntl.LOCK_UN)
        finally:
            self.fd.close()
            self.fd = None


def default_execute(argv, cwd=None, env=None, timeout=900):
    proc = subprocess.run(
        argv, cwd=cwd, env=env, timeout=timeout,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    return proc.returncode, proc.stdout, proc.stderr


def _step(name, status, exit_code=None, detail=""):
    return {"name": name, "status": status, "exit_code": exit_code, "detail": detail[:400]}


def _load_list(path):
    data = outbox.load_json(path, [])
    return data if isinstance(data, list) else []


def run_once(config=None, execute=None, gmail_collect=None, now=None):
    """Run one collection pass. Returns the run summary dict."""
    cfg = dict(config or {})
    workspace = Path(cfg.get("workspace") or os.environ.get("JOBBOT_ROOT") or paths.WORKSPACE)
    outbox_dir = Path(cfg.get("outbox") or os.environ.get("JOBCOLLECTOR_OUTBOX") or paths.OUTBOX)
    jobkit = Path(cfg.get("jobkit") or os.environ.get("JOBKIT_DIR") or paths.JOBKIT)
    lock_path = Path(cfg.get("lock") or os.environ.get("JOBCOLLECTOR_LOCK") or paths.LOCK)
    execute = execute or default_execute
    gmail_collect = gmail_collect or gmail_intake.collect
    started = now or utcnow()
    rid = cfg.get("run_id") or run_id_now(started)

    lock = Lock(lock_path)
    if not lock.acquire():
        summary = {
            "id": rid,
            "started_at": started.isoformat(),
            "finished_at": utcnow().isoformat(),
            "status": "skipped_locked",
            "new_leads": 0,
            "steps": [_step("lock", "skipped", 0, "another run holds the lock")],
        }
        outbox_dir.mkdir(parents=True, exist_ok=True)
        outbox.write_run(outbox_dir, summary)
        return summary

    run_dir = outbox.runs_dir(outbox_dir) / rid
    run_dir.mkdir(parents=True, exist_ok=True)
    steps = []
    status = "ok"
    new_leads = 0
    owned_before = snapshot_owned(workspace)

    env = os.environ.copy()
    env["JOBBOT_ROOT"] = str(workspace)
    env["JOBKIT_DIR"] = str(jobkit)

    def invoke(tool, args, timeout=900):
        script = find_tool(tool, workspace=workspace, jobkit=jobkit)
        argv = [python_bin(), str(script), "--root", str(workspace), *args]
        code, stdout, stderr = execute(argv, cwd=str(run_dir), env=env, timeout=timeout)
        detail = (stdout or "").strip().splitlines()
        last = detail[-1] if detail else (stderr or "").strip().splitlines()[-1:] or [""]
        if isinstance(last, list):
            last = last[0] if last else ""
        return code, last, stdout, stderr

    try:
        if not workspace.is_dir() or not (workspace / ".jobbot-root").exists():
            raise RunnerError(
                "workspace missing or not a jobkit workspace: copy it to " + str(workspace)
            )

        # 1. Gmail intake (read-only). Writes only into this run's outbox dir.
        incoming = run_dir / "incoming.json"
        try:
            gres = gmail_collect(incoming)
            steps.append(_step("gmail_intake", gres.get("status", "ok"),
                               gres.get("exit_code", 0), gres.get("detail", "")))
            if gres.get("status") == "error":
                status = "partial"
        except Exception as e:
            incoming.write_text("[]\n", encoding="utf-8")
            steps.append(_step("gmail_intake", "error", 1, str(e)))
            status = "partial"

        # 2. parse_alerts.py — never --mark-processed.
        alerts = run_dir / "alerts.json"
        if incoming.exists() and incoming.stat().st_size > 3:
            code, detail, _, err = invoke(
                "parse_alerts.py", [str(incoming), "--out", str(alerts)]
            )
            steps.append(_step("parse_alerts", "ok" if code == 0 else "error", code,
                               detail or err))
            if code != 0:
                status = "partial"
        else:
            alerts.write_text("[]\n", encoding="utf-8")
            steps.append(_step("parse_alerts", "skipped", 0, "no incoming alerts"))

        # 3. ats_scan.py RUN_DIR — no --refresh-boards (that writes boards.json).
        code, detail, _, err = invoke("ats_scan.py", [str(run_dir)], timeout=1200)
        steps.append(_step("ats_scan", "ok" if code == 0 else "error", code, detail or err))
        if code != 0:
            status = "partial"

        # 4. linkedin_scan.py --out RUN_DIR. Exit 3 = rate limited: stop LinkedIn, no retry.
        linkedin_blocked = False
        code, detail, _, err = invoke(
            "linkedin_scan.py", ["--out", str(run_dir)], timeout=1200
        )
        if code == 3:
            linkedin_blocked = True
            steps.append(_step("linkedin_scan", "rate_limited", 3,
                               detail or "LinkedIn rate limited; not retrying"))
            status = "partial"
        elif code == 0:
            steps.append(_step("linkedin_scan", "ok", 0, detail))
        else:
            linkedin_blocked = True
            steps.append(_step("linkedin_scan", "error", code, detail or err))
            status = "partial"

        # 5. linkedin_details.py on new.json. Skip if LinkedIn already backed off.
        new_cards = run_dir / "new.json"
        detailed = run_dir / "detailed.json"
        if linkedin_blocked:
            steps.append(_step("linkedin_details", "skipped", 3 if code == 3 else code,
                               "stopped after LinkedIn backoff"))
        elif new_cards.is_file():
            code, detail, _, err = invoke(
                "linkedin_details.py",
                ["--cards", str(new_cards), "--out", str(detailed)],
                timeout=1200,
            )
            if code == 3:
                steps.append(_step("linkedin_details", "rate_limited", 3,
                                   detail or "LinkedIn rate limited; not retrying"))
                status = "partial"
            elif code == 0:
                steps.append(_step("linkedin_details", "ok", 0, detail))
            else:
                steps.append(_step("linkedin_details", "error", code, detail or err))
                status = "partial"
        else:
            steps.append(_step("linkedin_details", "skipped", 0, "no new.json"))

        # 6. prefilter_fresh.py over collected cards.
        card_files = []
        for candidate in (alerts, run_dir / "hits.json",
                          detailed if detailed.is_file() else new_cards):
            if Path(candidate).is_file():
                card_files.append(str(candidate))
        fresh = run_dir / "fresh.json"
        if card_files:
            code, detail, _, err = invoke(
                "prefilter_fresh.py", ["--cards", *card_files, "--out", str(fresh)]
            )
            steps.append(_step("prefilter_fresh", "ok" if code == 0 else "error",
                               code, detail or err))
            if code != 0:
                status = "partial"
        else:
            fresh.write_text("[]\n", encoding="utf-8")
            steps.append(_step("prefilter_fresh", "skipped", 0, "no card files"))

        # 7. bulk_triage.py — jobkit's automatic prefilter only. No score_decide.
        judgments = run_dir / "judgments.json"
        candidates = run_dir / "candidates.json"
        if fresh.is_file():
            code, detail, _, err = invoke(
                "bulk_triage.py",
                ["--cards", str(fresh), "--out", str(judgments),
                 "--candidates", str(candidates)],
            )
            steps.append(_step("bulk_triage", "ok" if code == 0 else "error",
                               code, detail or err))
            if code != 0:
                status = "partial"
        else:
            steps.append(_step("bulk_triage", "skipped", 0, "no fresh.json"))

        leads = _load_list(candidates) if candidates.is_file() else _load_list(fresh)
        new_leads = outbox.merge_leads(outbox_dir, leads, rid, now=started.timestamp())
        assert_owned_untouched(workspace, owned_before)
    except RunnerError as e:
        status = "error"
        steps.append(_step("guard", "error", 1, str(e)))
    except Exception as e:
        status = "error"
        steps.append(_step("runner", "error", 1, str(e)))
    finally:
        try:
            assert_owned_untouched(workspace, owned_before)
        except RunnerError as e:
            status = "error"
            steps.append(_step("guard", "error", 1, str(e)))
        lock.release()

    summary = {
        "id": rid,
        "started_at": started.isoformat(),
        "finished_at": utcnow().isoformat(),
        "status": status,
        "new_leads": new_leads,
        "steps": steps,
    }
    outbox.write_run(outbox_dir, summary)
    return summary


def main(argv=None):
    summary = run_once()
    print(json.dumps({k: summary[k] for k in ("id", "status", "new_leads")},
                     separators=(",", ":")))
    if summary["status"] == "error":
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
