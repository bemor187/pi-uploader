"""Default install paths. Tests override these with temp directories."""
import os
from pathlib import Path

APP = Path(os.environ.get("JOBCOLLECTOR_APP", "/opt/jobcollector"))
JOBKIT = Path(os.environ.get("JOBKIT_DIR", str(APP / "jobkit")))
WORKSPACE = Path(os.environ.get("JOBBOT_ROOT", "/var/lib/jobcollector/job-search"))
DATA = Path(os.environ.get("JOBCOLLECTOR_DATA", "/var/lib/jobcollector"))
OUTBOX = Path(os.environ.get("JOBCOLLECTOR_OUTBOX", str(DATA / "outbox")))
STATE = Path(os.environ.get("JOBCOLLECTOR_STATE", str(DATA / "state")))
LOCK = Path(os.environ.get("JOBCOLLECTOR_LOCK", str(DATA / "run.lock")))
ENV_FILE = Path(os.environ.get("JOBCOLLECTOR_ENV", "/etc/jobcollector.env"))

# Files the main job bot owns. The collector may read the log for dedup, never write these.
OWNED_BY_MAIN_BOT = ("application_log.csv", "inbox/processed_alerts.json")

FORBIDDEN_TOOLS = (
    "score_decide.py",
    "bulk_append.py",
    "build_package.py",
    "log.py",
    "run_summary.py",
)

# jobkit scripts the collector is allowed to invoke, relative to a skills tree.
TOOL_PATHS = {
    "parse_alerts.py": "jobkit-email-alerts/scripts/parse_alerts.py",
    "ats_scan.py": "jobkit-ats-sweep/scripts/ats_scan.py",
    "linkedin_scan.py": "jobkit-linkedin-scan/scripts/linkedin_scan.py",
    "linkedin_details.py": "jobkit-linkedin-scan/scripts/linkedin_details.py",
    "prefilter_fresh.py": "jobkit-score-decide/scripts/prefilter_fresh.py",
    "bulk_triage.py": "jobkit-score-decide/scripts/bulk_triage.py",
}
