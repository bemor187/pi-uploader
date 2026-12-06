"""Append-only savings ledger. Stdlib only. Records never store prompt text.

Token counts are chars/4 unless the record carries tokens_in/tokens_out.
Real counts win. Dollar figures that use pricing.json are API list-price
estimates, not subscription charges.
"""
import json
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

CALLERS = ("claude-code", "grok-build", "grok-bot", "codex", "chatgpt", "other")
CHART_LANES = ("mac", "ps4", "msi", "free", "deepseek")
OUTCOMES = ("pass", "fail", "refusal", "busy")
_ATTEMPT_FROM = {
    "ok": "pass",
    "pass": "pass",
    "busy": "busy",
    "cooled": "busy",
    "refused": "refusal",
    "refusal": "refusal",
    "down": "fail",
    "failed": "fail",
    "fail": "fail",
}
_RECENT = {"pass": "P", "fail": "F", "refusal": "R", "busy": "B"}
_LIVE = {"pass": "up", "busy": "busy", "fail": "down", "refusal": "down"}
_SCORE_WINDOW = 50
_MIN_RUNS = 10
_PROBATION = 0.7
_RETIRE = 0.5
LANE_OF = {
    "garlic": "ps4",
    "ps4": "ps4",
    "msi": "msi",
    "mac": "mac",
    "macbook": "mac",
    "groq": "free",
    "gemini": "free",
    "openrouter": "free",
    "free": "free",
    "deepseek": "deepseek",
}
_JOB_ID = re.compile(r"[A-Za-z0-9_-]{1,80}")
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_lock = threading.Lock()


def ledger_path():
    import os
    data = os.environ.get("OVERSEER_DATA", "/var/lib/overseer")
    return Path(data) / "savings.jsonl"


def pricing_path():
    return Path(__file__).with_name("pricing.json")


def load_prices(path=None):
    with open(path or pricing_path(), encoding="utf-8") as f:
        return json.load(f)


def canon_caller(value):
    text = str(value or "").strip().lower()
    return text if text in CALLERS else "other"


def canon_lane(value):
    text = str(value or "").strip().lower()
    if text in LANE_OF:
        return LANE_OF[text]
    return (text or "other")[:32]


def _day_tokens(value):
    if isinstance(value, dict):
        return _int(value.get("tokens"))
    return _int(value)


def _int(value, default=0):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return number if number > 0 else 0


def _float(value, default=0.0):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if number > 0 else 0.0


def _attempt_outcome(value):
    return _ATTEMPT_FROM.get(str(value or "").strip().lower())


def _normalize_attempts(raw):
    """Lane tries for one job. Extra keys, including prompt text, are dropped."""
    incoming = raw.get("attempts") if isinstance(raw, dict) else None
    if not isinstance(incoming, list):
        return []
    cleaned = []
    for item in incoming[:20]:
        if not isinstance(item, dict):
            continue
        outcome = _attempt_outcome(item.get("outcome"))
        if not outcome:
            continue
        one = {"lane": canon_lane(item.get("lane")), "outcome": outcome}
        model = str(item.get("model") or "")[:80]
        if model:
            one["model"] = model
        if item.get("secs") is not None:
            one["secs"] = round(_float(item.get("secs")), 3)
        cleaned.append(one)
    return cleaned


def normalize_job(raw):
    """Keep the ledger fields only. prompt, response, and any other key are dropped."""
    if not isinstance(raw, dict):
        raise ValueError("record must be an object")
    chars_in = _int(raw.get("chars_in"))
    chars_out = _int(raw.get("chars_out"))
    est_in = _int(raw["est_tokens_in"]) if "est_tokens_in" in raw else chars_in // 4
    est_out = _int(raw["est_tokens_out"]) if "est_tokens_out" in raw else chars_out // 4
    outcome = raw.get("outcome")
    rec = {
        "record": "job",
        "ts": _float(raw.get("ts"), time.time()),
        "caller": canon_caller(raw.get("caller")),
        "lane": canon_lane(raw.get("lane")),
        "model": str(raw.get("model") or "")[:80],
        "kind": str(raw.get("kind") or "")[:32],
        "chars_in": chars_in,
        "chars_out": chars_out,
        "est_tokens_in": est_in,
        "est_tokens_out": est_out,
        "outcome": outcome if outcome in OUTCOMES else "fail",
        "secs": round(_float(raw.get("secs")), 3),
    }
    if raw.get("tokens_in") is not None or raw.get("tokens_out") is not None:
        rec["tokens_in"] = _int(raw.get("tokens_in"))
        rec["tokens_out"] = _int(raw.get("tokens_out"))
    job_id = str(raw.get("job_id") or "")
    if _JOB_ID.fullmatch(job_id):
        rec["job_id"] = job_id
    attempts = _normalize_attempts(raw)
    if attempts:
        rec["attempts"] = attempts
    return rec


def normalize_usage(raw):
    """A cumulative paid-usage snapshot. Latest row per service wins. No prompt text."""
    if not isinstance(raw, dict):
        raise ValueError("record must be an object")
    days = {}
    incoming = raw.get("days") if isinstance(raw.get("days"), dict) else {}
    for day, info in incoming.items():
        if not _DAY.fullmatch(str(day)) or not isinstance(info, dict):
            continue
        days[str(day)] = _int(info.get("tokens"))
    return {
        "record": "usage",
        "ts": _float(raw.get("ts"), time.time()),
        "service": str(raw.get("service") or "")[:40],
        "tokens": _int(raw.get("tokens")),
        "days": days,
        "source": str(raw.get("source") or "")[:80],
    }


def normalize_reset(raw):
    """One manual score reset. Later scoring ignores earlier tries on this lane."""
    if not isinstance(raw, dict):
        raise ValueError("record must be an object")
    return {
        "record": "reset",
        "ts": _float(raw.get("ts"), time.time()),
        "lane": canon_lane(raw.get("lane")),
    }


def _is_usage(raw):
    return isinstance(raw, dict) and (
        raw.get("record") == "usage" or (
            "service" in raw and "lane" not in raw and "outcome" not in raw))


def _is_reset(raw):
    return isinstance(raw, dict) and raw.get("record") == "reset"


def _has_job(path, job_id):
    if not path.exists():
        return False
    needle = '"job_id":"' + job_id + '"'
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            if needle in line:
                return True
    return False


def append(path, raw):
    if _is_usage(raw):
        rec = normalize_usage(raw)
    elif _is_reset(raw):
        rec = normalize_reset(raw)
    else:
        rec = normalize_job(raw)
    path = Path(path)
    with _lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        if rec.get("job_id") and _has_job(path, rec["job_id"]):
            return {"stored": False, "duplicate": True}
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(rec, separators=(",", ":")) + "\n")
    return {"stored": True, "duplicate": False}


def load(path):
    path = Path(path)
    if not path.exists():
        return []
    rows = []
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(rec, dict):
                rows.append(rec)
    return rows


def counted_tokens(rec):
    """Return (tokens_in, tokens_out, estimated). Real counts win over chars/4."""
    if "tokens_in" in rec or "tokens_out" in rec:
        return _int(rec.get("tokens_in")), _int(rec.get("tokens_out")), False
    if "est_tokens_in" in rec or "est_tokens_out" in rec:
        return _int(rec.get("est_tokens_in")), _int(rec.get("est_tokens_out")), True
    return _int(rec.get("chars_in")) // 4, _int(rec.get("chars_out")) // 4, True


def _price(prices, service):
    table = prices.get("services") if isinstance(prices, dict) else None
    row = table.get(service) if isinstance(table, dict) else None
    if not isinstance(row, dict):
        return None
    if "input_per_million" not in row or "output_per_million" not in row:
        return None
    return row


def _dollars(row, tokens_in, tokens_out):
    return (tokens_in * float(row["input_per_million"])
            + tokens_out * float(row["output_per_million"])) / 1_000_000


def _utc_day(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")


def _day_start(day):
    return datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp()


def _latest_usage(records):
    latest = {}
    for rec in records:
        if rec.get("record") != "usage":
            continue
        service = str(rec.get("service") or "")
        if not service:
            continue
        prev = latest.get(service)
        if prev is None or _float(rec.get("ts")) >= _float(prev.get("ts")):
            latest[service] = rec
    return latest


def _spent_tokens(snapshot, start, end):
    """Tokens from a usage snapshot inside [start, end). None if this window cannot be known."""
    if not snapshot:
        return None
    days = snapshot.get("days") if isinstance(snapshot.get("days"), dict) else {}
    if days:
        total = 0
        for day, tokens in days.items():
            if not _DAY.fullmatch(str(day)):
                continue
            stamp = _day_start(str(day))
            if start is not None and stamp < start:
                continue
            if end is not None and stamp >= end:
                continue
            total += _day_tokens(tokens)
        return total
    if start is None and end is None:
        return _int(snapshot.get("tokens"))
    return None


def _window(records, prices, usage, start, end):
    jobs_offloaded = 0
    jobs_paid = 0
    tokens_saved = 0
    deepseek_tokens = 0
    deepseek_usd = 0.0
    deepseek_priced = _price(prices, "deepseek") is not None
    saved_by_service = {}
    dollars_by_service = {}
    unpriced = False
    callers = {}

    for rec in records:
        if rec.get("record") in ("usage", "reset"):
            continue
        stamp = _float(rec.get("ts"))
        if start is not None and stamp < start:
            continue
        if end is not None and stamp >= end:
            continue
        caller = canon_caller(rec.get("caller"))
        lane = canon_lane(rec.get("lane"))
        outcome = rec.get("outcome") if rec.get("outcome") in OUTCOMES else "fail"
        tokens_in, tokens_out, _estimated = counted_tokens(rec)
        bucket = callers.setdefault(caller, {"jobs": 0, "tokens_saved": 0})
        if outcome != "pass":
            continue
        bucket["jobs"] += 1
        if lane == "deepseek":
            jobs_paid += 1
            deepseek_tokens += tokens_in + tokens_out
            row = _price(prices, "deepseek")
            if row is not None:
                deepseek_usd += _dollars(row, tokens_in, tokens_out)
            continue
        jobs_offloaded += 1
        tokens_saved += tokens_in + tokens_out
        saved_by_service[caller] = saved_by_service.get(caller, 0) + tokens_in + tokens_out
        callers[caller]["tokens_saved"] += tokens_in + tokens_out
        row = _price(prices, caller)
        if row is None or dollars_by_service.get(caller) is None and caller in dollars_by_service:
            unpriced = True
            dollars_by_service[caller] = None
        else:
            dollars_by_service[caller] = dollars_by_service.get(caller, 0) + _dollars(
                row, tokens_in, tokens_out)

    services = set(saved_by_service) | set(usage)
    by_service = []
    spend_blocks_share = False
    spent_sum = 0
    for service in sorted(services):
        if service == "deepseek":
            continue
        saved = saved_by_service.get(service, 0)
        spent = _spent_tokens(usage.get(service), start, end)
        known = spent is not None
        if saved and not known:
            spend_blocks_share = True
        if known:
            spent_sum += spent
        dollars = dollars_by_service.get(service)
        if saved == 0:
            usd_est = 0.0
        elif dollars is None:
            usd_est = None
        else:
            usd_est = round(dollars, 6)
        by_service.append({
            "service": service,
            "tokens_saved": saved,
            "usd_saved_est": usd_est,
            "spend_known": known,
            "tokens_spent": spent if known else None,
        })

    if tokens_saved and (unpriced or spend_blocks_share):
        share = None
    elif not tokens_saved and not spent_sum and not deepseek_tokens:
        share = None
    elif unpriced or spend_blocks_share:
        share = None
    else:
        denom = tokens_saved + spent_sum + deepseek_tokens
        share = round(tokens_saved / denom, 6) if denom else None

    priced_dollars = [v for v in dollars_by_service.values() if v is not None]
    if unpriced or not priced_dollars and tokens_saved:
        usd_saved = None
    elif not tokens_saved:
        usd_saved = 0.0
    else:
        usd_saved = round(sum(priced_dollars), 6)

    totals = {
        "jobs_offloaded": jobs_offloaded,
        "jobs_paid": jobs_paid,
        "tokens_saved": tokens_saved,
        "usd_saved_est": usd_saved,
        "deepseek_usd": None if not deepseek_priced else round(deepseek_usd, 6),
        "offload_share": share,
    }
    by_caller = [
        {"caller": name, "jobs": info["jobs"], "tokens_saved": info["tokens_saved"]}
        for name, info in sorted(callers.items()) if info["jobs"]
    ]
    return totals, by_service, by_caller


def _job_attempts(rec):
    """One row's lane tries. A row with no attempts list counts as its single outcome."""
    if rec.get("record") in ("usage", "reset"):
        return []
    parsed = _normalize_attempts(rec)
    if parsed:
        return parsed
    outcome = rec.get("outcome") if rec.get("outcome") in OUTCOMES else None
    if outcome is None:
        return []
    one = {"lane": canon_lane(rec.get("lane")), "outcome": outcome}
    model = str(rec.get("model") or "")[:80]
    if model:
        one["model"] = model
    if rec.get("secs") is not None:
        one["secs"] = round(_float(rec.get("secs")), 3)
    return [one]


def _latest_resets(records):
    latest = {}
    for rec in records:
        if rec.get("record") != "reset":
            continue
        lane = canon_lane(rec.get("lane"))
        stamp = _float(rec.get("ts"))
        if lane not in latest or stamp >= latest[lane]:
            latest[lane] = stamp
    return latest


def _median_ms(samples):
    if not samples:
        return None
    ordered = sorted(samples)
    count = len(ordered)
    mid = count // 2
    if count % 2:
        median = ordered[mid]
    else:
        median = (ordered[mid - 1] + ordered[mid]) / 2.0
    return int(round(median * 1000))


def lane_scores(records, now):
    """Perform-or-die board. Score uses the last 50 tries on that lane.

    runs are pass + fail. A refusal or a busy try is not a run. Under 10 runs
    the verdict is trial. Below 0.5 is retired, below 0.7 is probation.
    A try counts as a failover when it is not a pass and a later try in the
    same job uses a different lane. Tries strictly before that lane's newest
    reset record are ignored.
    """
    today = _utc_day(now)
    resets = _latest_resets(records)
    per = {lane: [] for lane in CHART_LANES}
    for rec in records:
        attempts = _job_attempts(rec)
        if not attempts:
            continue
        stamp = _float(rec.get("ts"))
        fell = set()
        last_index = {}
        for index, item in enumerate(attempts):
            last_index[item["lane"]] = index
            if item["outcome"] == "pass":
                continue
            if any(later["lane"] != item["lane"] for later in attempts[index + 1:]):
                fell.add(item["lane"])
        for index, item in enumerate(attempts):
            lane = item["lane"]
            if lane not in per:
                continue
            if stamp < resets.get(lane, 0):
                continue
            per[lane].append({
                "outcome": item["outcome"],
                "model": item.get("model") or "",
                "secs": item.get("secs"),
                "failover": lane in fell and index == last_index.get(lane),
                "today": _utc_day(stamp) == today,
            })
    board = []
    for lane in CHART_LANES:
        events = per[lane]
        window = events[-_SCORE_WINDOW:]
        passes = sum(1 for item in window if item["outcome"] == "pass")
        fails = sum(1 for item in window if item["outcome"] == "fail")
        runs = passes + fails
        if runs == 0:
            score = None
            verdict = "trial"
        else:
            score = round((passes + 1) / (runs + 2), 4)
            if runs < _MIN_RUNS:
                verdict = "trial"
            elif score < _RETIRE:
                verdict = "retired"
            elif score < _PROBATION:
                verdict = "probation"
            else:
                verdict = "performing"
        pass_secs = []
        for item in window:
            if item["outcome"] != "pass" or item["secs"] is None:
                continue
            pass_secs.append(_float(item["secs"]))
        model = ""
        for item in reversed(window):
            if item["model"]:
                model = item["model"]
                break
        row = {
            "lane": lane,
            "model": model,
            "jobs_today": sum(1 for item in events if item["today"]),
            "pass": passes,
            "fail": fails,
            "refusals": sum(1 for item in window if item["outcome"] == "refusal"),
            "failovers": sum(1 for item in window if item["failover"]),
            "score": score,
            "verdict": verdict,
            "recent": "".join(_RECENT[item["outcome"]] for item in window),
        }
        p50 = _median_ms(pass_secs)
        if p50 is not None:
            row["p50_ms"] = p50
        if window:
            row["status"] = _LIVE[window[-1]["outcome"]]
        board.append(row)
    return board


def summarize(records, prices, now=None):
    now = time.time() if now is None else float(now)
    usage = _latest_usage(records)
    today = _day_start(_utc_day(now))
    windows = {
        "today": today,
        "days_7": now - 7 * 86400,
        "all": None,
    }
    packed = {}
    for name, start in windows.items():
        end = today + 86400 if name == "today" else None
        totals, by_service, by_caller = _window(records, prices, usage, start, end)
        packed[name] = {
            "totals": totals,
            "by_service": by_service,
            "by_caller": by_caller,
        }
    daily = []
    for age in range(13, -1, -1):
        day = _utc_day(now - age * 86400)
        start = _day_start(day)
        lanes = {lane: 0 for lane in CHART_LANES}
        for rec in records:
            if rec.get("record") in ("usage", "reset") or rec.get("outcome") != "pass":
                continue
            stamp = _float(rec.get("ts"))
            if stamp < start or stamp >= start + 86400:
                continue
            lane = canon_lane(rec.get("lane"))
            if lane in lanes:
                lanes[lane] += 1
        daily.append({"date": day, "lanes": lanes})
    all_time = packed["all"]
    return {
        "generated": now,
        "timezone": "UTC",
        "estimates": {
            "tokens": "chars/4 unless tokens_in and tokens_out are set; real counts win",
            "usd_saved_est": "API list price for the caller's service, not a subscription charge",
            "deepseek_usd": "peak cache-miss rate from pricing.json; off-peak is half; upper bound",
            "paid_spend": "only services with a usage snapshot; otherwise spend unknown",
        },
        "totals": all_time["totals"],
        "daily": daily,
        "by_service": all_time["by_service"],
        "by_caller": all_time["by_caller"],
        "windows": packed,
        "lanes": lane_scores(records, now),
    }
