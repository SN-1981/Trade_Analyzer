"""P5 5.2: age unresolved EXIT/TRIM directives and limit their device push to once a day.

State lives under ``exit_directives`` in alert_state.json, beside the event-alert fingerprints.
Every public function fails soft.
"""
from __future__ import annotations

import json
import logging
import os
from datetime import date
from typing import Any, Dict, List, Optional

from directive_presenter import present_stock_directive

STATE_KEY = "exit_directives"
ESCALATE_DAY = 3
_logger = logging.getLogger("sutrana.exit_aging")


def _path(state_path: Optional[str] = None) -> str:
    return state_path or os.getenv("SUTRANA_ALERT_STATE_PATH", "alert_state.json")


def _load(path: str) -> Dict[str, Any]:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(path: str, state: Dict[str, Any]) -> None:
    from state_io import atomic_write_json
    atomic_write_json(path, state)


def first_seen(ticker: str, state_path: Optional[str] = None) -> Optional[str]:
    """Date the standing directive first fired, or None."""
    entry = (_load(_path(state_path)).get(STATE_KEY) or {}).get(str(ticker).upper())
    return entry.get("first_seen") if isinstance(entry, dict) else None


def clear_ticker(ticker: str, state_path: Optional[str] = None) -> None:
    """Forget a closed ticker at once. Fails soft."""
    try:
        path = _path(state_path)
        state = _load(path)
        entries = state.get(STATE_KEY)
        if isinstance(entries, dict) and entries.pop(str(ticker).upper(), None) is not None:
            _save(path, state)
    except Exception as exc:  # noqa: BLE001
        _logger.warning("exit aging not cleared for %s: %s", ticker, exc)


def short_date(iso: str) -> str:
    return date.fromisoformat(iso).strftime("%d-%b")


def age_text(info: Dict[str, Any]) -> str:
    text = f"unresolved since {short_date(info['since'])} (day {info['day']})"
    if info.get("ret_pct") is not None:
        text += f" · {float(info['ret_pct']):+.1f}% since directive (interim)"
    return text


def update(stock_decisions: Optional[List[Dict[str, Any]]], interim: Optional[Dict[str, Any]], today: str,
           state_path: Optional[str] = None, write: bool = True) -> Dict[str, Dict[str, Any]]:
    """Return {ticker: info} for the EXIT/TRIM directives standing now, and persist their ages.

    Pass ``write=False`` on stale data or dry runs so nothing is aged or cleared.
    """
    try:
        from portfolio_manager import count_trading_days
        path = _path(state_path)
        state = _load(path)
        stored = state.get(STATE_KEY)
        entries: Dict[str, Any] = dict(stored) if isinstance(stored, dict) else {}
        history = (interim or {}).get("tickers") or {}
        out: Dict[str, Dict[str, Any]] = {}
        for sd in stock_decisions or []:
            pres = present_stock_directive(sd)
            ticker = str(sd.get("ticker") or "").upper()
            if not ticker or not pres or pres["label"] not in ("EXIT", "TRIM"):
                continue
            label = pres["label"]
            prior = history.get(ticker) or {}
            entry = entries.get(ticker)
            if not isinstance(entry, dict) or entry.get("cleared", today) < today:
                since = str(prior.get("since") or today)[:10]
                entry = {"first_seen": min(since, today), "last_push": "", "escalated": False,
                         "directive": label, "changed_on": today}
            else:
                entry = dict(entry)
                entry.pop("cleared", None)
                if entry.get("directive") != label:
                    # TRIM turning into EXIT is a new instruction: allow one more push today.
                    if label == "EXIT":
                        entry["last_push"] = ""
                    entry.update(directive=label, changed_on=today)
            entries[ticker] = entry
            day = count_trading_days(date.fromisoformat(entry["first_seen"]), date.fromisoformat(today))
            out[ticker] = {"directive": label, "since": entry["first_seen"], "day": day,
                           "full": entry["changed_on"] == today, "ret_pct": prior.get("ret_pct"),
                           "due": entry["last_push"] != today,
                           "escalate": day >= ESCALATE_DAY and not entry["escalated"]}
        # A directive that stops is kept for the rest of the day, so a flicker cannot push twice.
        for ticker in list(entries):
            if ticker not in out:
                cleared = entries[ticker].setdefault("cleared", today)
                if cleared < today:
                    del entries[ticker]
        if write and (entries or stored):
            state[STATE_KEY] = entries
            _save(path, state)
        return out
    except Exception as exc:  # noqa: BLE001 - reporting aid, never fail the interval
        _logger.warning("exit aging skipped: %s", exc)
        return {}


def mark_pushed(payload: str, aging: Optional[Dict[str, Any]], today: str,
                state_path: Optional[str] = None) -> List[str]:
    """Record the exits named in a delivered push. Returns their tickers."""
    try:
        path = _path(state_path)
        state = _load(path)
        entries = state.get(STATE_KEY) or {}
        sent = []
        headline = f"{str(payload).split('|', 1)[0]} "
        for ticker, info in (aging or {}).items():
            if ticker in entries and f"{info['directive']} {ticker} " in headline.replace(",", " "):
                entries[ticker]["last_push"] = today
                if info["day"] >= ESCALATE_DAY:
                    entries[ticker]["escalated"] = True
                sent.append(ticker)
        if sent:
            _save(path, state)
        return sent
    except Exception as exc:  # noqa: BLE001
        _logger.warning("exit push not recorded: %s", exc)
        return []
