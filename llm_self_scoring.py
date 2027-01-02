"""P8: score the LLM's own desk commentary against the next Nifty reading.

Display and prompt calibration only. Nothing that calibrates or scores forecasts or decisions may import
this module (tests/test_llm_self_scoring.py enforces it).
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

import llm_payload
from intraday_hits import MAX_GAP_MIN, MIN_GAP_MIN, SESSION_END, SESSION_START
from state_io import atomic_write_json

FALLBACK_MODEL = "pure-python-fallback"
PRIOR_DAYS, PRIOR_DAYS_MAX_AGE = 2, 7  # journals exist only on session days; skip ones over a week old
DEFAULT_LOOKBACK, DEFAULT_BUDGET = 5, 150
R1_WINDOW, R1_MIN_HITS = 5, 2

RULES = (
    "R1: under 2/5 on last 5 graded: give your real call at LOW confidence and say calibrating.\n"
    "R2: no HIGH confidence unless the record supports it.\n"
    "R3: leg under self-healing escalation: back it before new rolls.\n"
    "R4: bias gate off: engine priors are uncalibrated."
)
ASK_DIRECTION = " End bullet 1 with your call and confidence, e.g. BULLISH (MED): BULLISH, BEARISH or NEUTRAL; HIGH, MED or LOW."
ASK_CALIBRATION = " If a calibration rule fired, append one line 'CALIBRATION: <rule>'."

_NUMBERED = re.compile(r"^\s{0,1}(?:[*\-•#]+\s*)?\*{0,2}\d[.)]\s*")
_BULLET = re.compile(r"^\s{0,1}[*\-•]\s+")
# The closing "BULLISH (MED)" verdict. Without brackets the confidence must be upper-case ("bullish, high gamma").
_TAG = re.compile(r"\b((?i:BULLISH|BEARISH|NEUTRAL|RANGEBOUND))\b[\s*:\-—|]*"
                  r"(?:\(\s*(?i:confidence\s*:?\s*)?((?i:HIGH|MEDIUM|MED|LOW))\b|(HIGH|MEDIUM|MED|LOW)\b)")
_CONF = (re.compile(r"\b(HIGH|MEDIUM|MED|LOW)[\s\-]+confidence\b", re.I),
         re.compile(r"\bconfidence\s*[:\-]?\s*\*{0,2}(HIGH|MEDIUM|MED|LOW)\b", re.I),
         # bare tokens must be upper-case and closing, so "day low" or "high gamma" do not count
         re.compile(r"\b(HIGH|MEDIUM|MED|LOW)\b[\s).*]*$"))
_NEGATED = re.compile(r"\b(?:not|no|non|never)[\s\-]+(?:\w+\s+)?(?:BULLISH|BEARISH)\b", re.I)


def enabled() -> bool:
    return os.getenv("SUTRANA_LLM_SELF_SCORING", "1").strip().lower() not in ("0", "false", "no", "off")


def _env_int(name: str, default: int) -> int:
    try:
        value = int(os.getenv(name, "") or default)
    except ValueError:
        return default
    return value if value > 0 else default


def state_path(state_dir: str, day: str) -> str:
    return os.path.join(state_dir, f"llm_calls_{day}.json")


def _load(path: str) -> Dict[str, Any]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("calls"), list):
            return data
    except (OSError, ValueError):
        pass
    return {"calls": [], "hits": 0, "graded": 0}


def _day(now: datetime) -> str:
    return now.strftime("%Y-%m-%d")


def _live(now: datetime, nifty_spot: float, data_is_stale: bool, write: bool) -> bool:
    return bool(write and not data_is_stale and nifty_spot and float(nifty_spot) > 0
                and SESSION_START <= now.strftime("%H:%M") <= SESSION_END)


# ------------------------------------------------------------------ extraction
def _first_bullet(content: str) -> str:
    """The directional-consensus bullet (else the first bullet, else the first paragraph)."""
    lines = str(content or "").splitlines()
    starts = [i for i, ln in enumerate(lines) if _NUMBERED.match(ln) or _BULLET.match(ln)]
    named = [i for i, ln in enumerate(lines) if "directional consensus" in ln.lower()]
    if named:
        start = named[0]
    elif starts:
        start = starts[0]
    else:
        return str(content or "").strip().split("\n\n")[0]
    numbered = bool(_NUMBERED.match(lines[start]))
    block = [lines[start]]
    for ln in lines[start + 1:]:
        next_item = _NUMBERED.match(ln) or (not numbered and _BULLET.match(ln))
        if next_item or ln.lstrip(" *").upper().startswith("CALIBRATION"):
            break
        block.append(ln)
    return "\n".join(block).strip()


def extract_call(content: str) -> Tuple[str, Optional[str]]:
    """(BULLISH|BEARISH|NEUTRAL, HIGH|MED|LOW|None). Unclear or conflicting text is NEUTRAL."""
    text = _first_bullet(content)
    plain = _NEGATED.sub("", text)
    tags = _TAG.findall(plain)
    confidence = (tags[-1][1] or tags[-1][2]) if tags else None
    if confidence is None:
        for pattern in _CONF:
            found = pattern.search(text)
            if found:
                confidence = found.group(1)
                break
    confidence = {"MEDIUM": "MED"}.get(confidence.upper(), confidence.upper()) if confidence else None
    if tags:
        direction = tags[-1][0].upper()
    else:
        found_words = {w.upper() for w in re.findall(r"(?<![A-Za-z])(bullish|bearish)(?![A-Za-z])", plain, re.I)}
        direction = found_words.pop() if len(found_words) == 1 else "NEUTRAL"
    return (direction if direction in ("BULLISH", "BEARISH") else "NEUTRAL"), confidence


# ------------------------------------------------------------------ journal and grading
def record_call(state_dir: str, now: datetime, timestamp_str: str, interval_num: int, model: Optional[str],
                content: Optional[str], nifty_spot: float, data_is_stale: bool = False, write: bool = True,
                rules: Sequence[str] = ()) -> bool:
    """Journal one real provider call. The deterministic fallback is never journaled."""
    if not (enabled() and content and model and model != FALLBACK_MODEL
            and _live(now, nifty_spot, data_is_stale, write)):
        return False
    path = state_path(state_dir, _day(now))
    st = _load(path)
    direction, confidence = extract_call(content)
    if "R1" in rules:  # journaled at LOW even if the model claims more
        confidence = "LOW"
    st["calls"].append({"time": timestamp_str, "interval": interval_num, "model": model, "direction": direction,
                        "confidence": confidence, "nifty_spot": float(nifty_spot),
                        "recorded_at": now.replace(tzinfo=None).isoformat(timespec="seconds"),
                        "graded": 0, "outcome": None})
    return atomic_write_json(path, st)


def grade_pending(state_dir: str, now: datetime, nifty_spot: float, data_is_stale: bool = False,
                  write: bool = True) -> Optional[str]:
    """Grade the latest call if this reading is the next interval. Returns "HIT", "MISS" or None."""
    if not (enabled() and _live(now, nifty_spot, data_is_stale, write)):
        return None
    path = state_path(state_dir, _day(now))
    st = _load(path)
    call = st["calls"][-1] if st["calls"] else None
    if not call or call.get("graded") or call.get("direction") not in ("BULLISH", "BEARISH"):
        return None
    gap = (now.replace(tzinfo=None) - datetime.fromisoformat(call["recorded_at"])).total_seconds() / 60.0
    delta = float(nifty_spot) - float(call["nifty_spot"])
    if not MIN_GAP_MIN <= gap <= MAX_GAP_MIN or delta == 0:
        return None
    hit = (delta > 0) == (call["direction"] == "BULLISH")
    call.update(graded=1, outcome="HIT" if hit else "MISS")
    st["graded"] += 1
    st["hits"] += int(hit)
    return call["outcome"] if atomic_write_json(path, st) else None


def _graded_calls(state_dir: str, now: datetime) -> List[Dict[str, Any]]:
    """Graded calls from today and the prior two journaled days, oldest first."""
    days = []
    for back in range(1, PRIOR_DAYS_MAX_AGE + 1):
        day = _day(now - timedelta(days=back))
        if os.path.exists(state_path(state_dir, day)):
            days.append(day)
        if len(days) == PRIOR_DAYS:
            break
    calls: List[Dict[str, Any]] = []
    for day in days[::-1] + [_day(now)]:
        calls += [c for c in _load(state_path(state_dir, day))["calls"] if c.get("graded")]
    return calls


def _hits(calls: Sequence[Dict[str, Any]]) -> int:
    return sum(1 for c in calls if c.get("outcome") == "HIT")


def track_record(state_dir: str, now: datetime, lookback: Optional[int] = None) -> Optional[str]:
    """Scored calls plus aggregates as prompt text; None when nothing has been graded."""
    if not enabled():
        return None
    calls = _graded_calls(state_dir, now)
    if not calls:
        return None
    last = calls[-(lookback or _env_int("SUTRANA_LLM_TRACK_RECORD_N", DEFAULT_LOOKBACK)):]
    window = calls[-R1_WINDOW:]
    listed = ", ".join(f"{c['direction']}/{c.get('confidence') or '-'} {c['outcome']}" for c in last)
    return (f"Last {R1_WINDOW}: {_hits(window)}/{len(window)} hits. 3 days: {_hits(calls)}/{len(calls)}.\n"
            f"Oldest first: {listed}")


def today_summary(state_dir: str, now: datetime) -> Optional[Dict[str, Any]]:
    """{"hits", "graded", "last"} for the brief; None until a call is graded today."""
    if not enabled():
        return None
    st = _load(state_path(state_dir, _day(now)))
    graded = [c for c in st["calls"] if c.get("graded")]
    if not graded:
        return None
    return {"hits": st["hits"], "graded": st["graded"], "last": graded[-1]["outcome"]}


# ------------------------------------------------------------------ preamble
def _window_hits(record: Optional[str]) -> Optional[int]:
    """Hits in the last 5 graded calls; None until 5 are graded."""
    found = re.search(rf"Last {R1_WINDOW}: (\d+)/{R1_WINDOW} hits", record or "")
    return int(found.group(1)) if found else None


def calibration_warning(record: Optional[str]) -> str:
    """The reader-facing warning while R1 holds, taken from the journal rather than the model. "" otherwise."""
    hits = _window_hits(record) if enabled() else None
    if hits is None or hits >= R1_MIN_HITS:
        return ""
    return f"Calibrating: {hits}/{R1_WINDOW} recent hits, don't act on this direction."


def fired_rules(record: str, learning_line: str, escalated: Sequence[str]) -> List[str]:
    rules = []
    hits = _window_hits(record)
    if hits is not None and hits < R1_MIN_HITS:
        rules.append("R1")
    if escalated:
        rules.append("R3")
    if "bias correction off" in (learning_line or ""):
        rules.append("R4")
    return rules  # R2 is a standing limit on the model, not an event


def build_preamble(record: Optional[str], learning_line: str = "", escalated: Sequence[str] = (),
                   budget: Optional[int] = None) -> str:
    """The prompt preamble within ``budget`` estimated tokens, or "" when the rules cannot fit.

    The rules and aggregates are never cut: the oldest listed calls go first, then the learning line.
    """
    if not record:
        return ""
    budget = budget or _env_int("SUTRANA_LLM_PREAMBLE_BUDGET", DEFAULT_BUDGET)
    head, _, listed = record.partition("\nOldest first: ")
    calls = listed.split(", ") if listed else []
    state = (learning_line or "unavailable").split()
    legs = f"Escalated: {', '.join(escalated)}. " if escalated else ""

    def render() -> str:
        body = head + (f"\nOldest first: {', '.join(calls)}" if calls else "")
        engine = (legs + " ".join(state)).strip()
        return (f"=== YOUR TRACK RECORD ===\n{body}\n"
                + (f"=== ENGINE LEARNING STATE ===\n{engine}\n" if engine else "")
                + f"=== CALIBRATION RULES ===\n{RULES}\n\n")

    text = render()
    while llm_payload.est_tokens(text) > budget and (calls or state):
        if len(calls) > 1:
            calls.pop(0)
        elif state:
            state.pop()
        else:
            calls.pop()
        text = render()
    return text if llm_payload.est_tokens(text) <= budget else ""


def rules_changed(state_dir: str, now: datetime, rules: Sequence[str]) -> bool:
    """True when the set of fired rules differs from the last one noted today."""
    path = state_path(state_dir, _day(now))
    st = _load(path)
    if list(rules) == st.get("calibration", []):
        return False
    st["calibration"] = list(rules)
    return atomic_write_json(path, st)
