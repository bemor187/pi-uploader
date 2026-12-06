"""Agent parsing and quota rules for overseer.

Pure functions: no FastAPI, no sockets. API keys are read from the environment
at call time and are never logged. `key=` in an AGENTS entry is an env var
name, never the secret itself.

Cloud agents (those with key=) are for a pinned /task only. An unpinned task
stays on local agents. Gemini, Groq, Cloudflare Workers AI, NVIDIA, and
OpenRouter :free may use prompts for training.
"""
import json
import logging
import os
import re
import time

log = logging.getLogger("overseer.routing")

# Env var names only. A pasted token (sk-..., mixed case) is rejected.
KEY_ENV_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
QUOTA_CODES = {"rate_limit_exceeded", "insufficient_quota", "RESOURCE_EXHAUSTED"}

# Seconds to skip an agent after HTTP 429 or an explicit quota error.
AGENT_COOLDOWN_S = float(os.environ.get("AGENT_COOLDOWN_S", "60"))

# In-flight chats, not requests per minute. Agents without key= stay at 1
# (the PS4 and the MSI each run one model). AGENT_SLOTS=groq=5,nvidia=2
# overrides a keyed agent. A value above MAX_CLOUD_SLOTS is clipped.
CLOUD_SLOTS = {"groq": 5, "nvidia": 2}
OTHER_CLOUD_SLOTS = 2
MAX_CLOUD_SLOTS = 8
_cool_until = {}


def _slot_overrides() -> dict:
    out = {}
    for part in os.environ.get("AGENT_SLOTS", "").split(","):
        part = part.strip()
        if not part or "=" not in part:
            continue
        name, _, num = part.partition("=")
        try:
            out[name.strip()] = int(num)
        except ValueError:
            continue
    return out


def agent_slots(agent: dict) -> int:
    """How many chats this agent may run at once.

    A local agent is always 1, even if AGENT_SLOTS names it.
    """
    if not agent.get("key_env"):
        return 1
    name = agent.get("name") or ""
    override = _slot_overrides().get(name)
    if override is not None and override >= 1:
        slots = override
    else:
        slots = CLOUD_SLOTS.get(name, OTHER_CLOUD_SLOTS)
    return max(1, min(int(slots), MAX_CLOUD_SLOTS))


def reset_cooldowns():
    _cool_until.clear()


def cool_agent(name: str, seconds: float = None, now: float = None):
    now = time.monotonic() if now is None else now
    seconds = AGENT_COOLDOWN_S if seconds is None else seconds
    _cool_until[name] = now + seconds


def cooling_left(name: str, now: float = None) -> float:
    now = time.monotonic() if now is None else now
    return _cool_until.get(name, 0) - now


def parse_agents(spec: str) -> list:
    """name=kind:URL[|model][|key=ENV_NAME],...

    kind is ollama or openai. key= names an environment variable. Fields after
    the URL may be in either order. A bad key name drops the entry and the
    value is not logged.
    """
    agents = []
    for item in filter(None, (s.strip() for s in spec.split(","))):
        name, _, rest = item.partition("=")
        name = name.strip()
        kind, _, target = rest.partition(":")
        url, _, tail = target.partition("|")
        if not name or kind not in ("ollama", "openai") or not url.strip():
            log.warning("ignoring bad AGENTS entry %s", name or "?")
            continue
        model, key_env, bad = None, None, False
        for field in (p.strip() for p in tail.split("|")):
            if not field:
                continue
            if field.startswith("key="):
                key_env = field[4:].strip()
                if not KEY_ENV_RE.match(key_env or ""):
                    log.warning("ignoring AGENTS entry %s: key must be an env var name", name)
                    bad = True
                    break
            elif "=" in field:
                log.warning("ignoring AGENTS entry %s: unknown field", name)
                bad = True
                break
            else:
                model = field
        if bad:
            continue
        url = url.strip().rstrip("/")
        # Gemini's OpenAI-compatible base is .../v1beta/openai, not .../v1.
        if kind == "openai" and "generativelanguage.googleapis.com" not in url:
            url = url.removesuffix("/v1")
        agents.append({
            "name": name,
            "kind": kind,
            "url": url,
            "model": model,
            "key_env": key_env,
            "free_only": "openrouter.ai" in url,
        })
    return agents


def openai_endpoints(url: str) -> tuple:
    """(chat_completions_url, models_url).

    Gemini is not under an extra /v1. Cloudflare chat is the same OpenAI
    path, but GET .../v1/models is HTTP 405. The list is GET
    .../models/search, and list_model_ids keeps the @cf name instead of
    the UUID. NVIDIA needs no special case.
    """
    base = url.rstrip("/")
    if "generativelanguage.googleapis.com" in base:
        return f"{base}/chat/completions", f"{base}/models"
    if "api.cloudflare.com" in base:
        root = base.removesuffix("/v1")
        return (
            f"{root}/v1/chat/completions",
            f"{root}/models/search?task=Text%20Generation&per_page=100",
        )
    base = base.removesuffix("/v1")
    return f"{base}/v1/chat/completions", f"{base}/v1/models"


def auth_headers(agent: dict) -> dict:
    """Bearer header from the named env var. Missing key raises with the name only."""
    key_env = agent.get("key_env")
    if not key_env:
        return {}
    value = os.environ.get(key_env, "").strip()
    if not value:
        raise RuntimeError(f"missing env {key_env}")
    return {"Authorization": f"Bearer {value}"}


def is_quota(status: int, body: str = "") -> bool:
    """429, or an explicit quota code. A bare HTTP 403 is not quota.

    Groq has returned Cloudflare 403 / error 1010 from this Pi. That is a
    real outage, not a cooldown.
    """
    if status == 403:
        return False
    if status == 429:
        return True
    try:
        err = json.loads(body) if body else {}
    except (ValueError, TypeError):
        return False
    code = ""
    if isinstance(err, dict):
        inner = err.get("error")
        if isinstance(inner, dict):
            code = str(inner.get("code") or inner.get("status") or "")
        elif inner is not None:
            code = str(inner)
        if not code:
            code = str(err.get("code") or err.get("status") or "")
    if code in QUOTA_CODES:
        return True
    low = code.lower()
    return "rate_limit" in low or "quota" in low


def reject_model(agent: dict, model: str) -> str:
    """Empty string if the model may be sent. OpenRouter is :free only."""
    if agent.get("free_only") and model and not str(model).endswith(":free"):
        return "model not free"
    return ""


def normalize_model_id(model_id: str) -> str:
    if model_id.startswith("models/"):
        return model_id[len("models/"):]
    return model_id


def list_model_ids(payload: dict) -> list:
    """OpenAI lists live under data[].id. Cloudflare search uses result[].

    A name that starts with @ is the callable id. The search UUID is not.
    """
    body = payload or {}
    rows = body.get("data") or body.get("result") or []
    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = row.get("name")
        if isinstance(name, str) and name.startswith("@"):
            raw = name
        else:
            raw = str(row.get("id") or "")
        mid = normalize_model_id(raw)
        if mid:
            out.append(mid)
    return out


def select_agents(agents: list, state: dict) -> list:
    """Unpinned routing order.

    Agents with an API key are left out. The delegate pins those by name.
    The last agent without a key stays even when the monitor marked it down,
    so a cloud agent appended to AGENTS cannot become the always-on fallback.
    """
    sticky = None
    for agent in agents:
        if not agent.get("key_env"):
            sticky = agent
    chosen = []
    for agent in agents:
        if agent.get("key_env"):
            continue
        down = state.get(f"agent:{agent['name']}", {}).get("ok") is False
        if agent is sticky or not down:
            chosen.append(agent)
    return chosen


def task_exhaustion(tried: list) -> int:
    """HTTP status when every agent in `tried` failed.

    409: every line is AgentBusy.
    429: at least one AgentCooling, and the rest are busy or cooling.
    503: anything else (a real failure, a missing model, an auth error).
    """
    if not tried:
        return 503

    def kind(line: str) -> str:
        if line.endswith(": AgentBusy"):
            return "busy"
        if line.endswith(": AgentCooling"):
            return "cooling"
        return "other"

    kinds = [kind(line) for line in tried]
    if all(k == "busy" for k in kinds):
        return 409
    if "cooling" in kinds and all(k in ("busy", "cooling") for k in kinds):
        return 429
    return 503
