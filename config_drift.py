#!/usr/bin/env python3
"""Config-drift detection (P3): fingerprint .env / validated config.
Snapshots the validated config at startup; on each check the live env is
re-validated and diffed. Drift is only *reported* (telemetry WARN) — the
running process keeps its already-validated config; restart to pick up
changes. Never raises.
"""
import hashlib
import json
import threading
import time
from typing import Dict, Optional
from structured_logging import _logger as logger
_LOCK = threading.Lock()
_BASELINE: Dict = {}
_BASELINE_HASH = ""
def _fingerprint(cfg: Dict) -> str:
    blob = json.dumps({k: str(v) for k, v in sorted(cfg.items())}, sort_keys=True).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()[:16]
def snapshot_baseline(validated_config: Dict) -> str:
    global _BASELINE, _BASELINE_HASH
    with _LOCK:
        _BASELINE = dict(validated_config or {})
        _BASELINE_HASH = _fingerprint(_BASELINE)
    logger.info("CONFIG_DRIFT", f"CONFIG_DRIFT baseline captured (hash={_BASELINE_HASH})")
    return _BASELINE_HASH
def check_drift(validated_config: Optional[Dict] = None, current: Optional[Dict] = None) -> Dict:
    """Diff current env (re-validated) against the startup baseline.
    `current` may be injected by tests; otherwise re-runs validate_config().
    Returns {"drift": bool, "changed": [...], "hash": ...}. Never raises.
    """
    with _LOCK:
        baseline, base_hash = dict(_BASELINE), _BASELINE_HASH
    if not baseline:
        return {"drift": False, "changed": [], "hash": base_hash,
                "reason": "no_baseline"}
    if current is None:
        try:
            from config_validator import validate_config
            current = validate_config()
        except Exception as exc:
            logger.warning("CONFIG_DRIFT", f"CONFIG_DRIFT re-validation failed: {exc}")
            return {"drift": True, "changed": ["<revalidation_failed>"],
                    "hash": base_hash}
    changed = sorted( k for k in set(baseline) | set(current) if str(baseline.get(k)) != str(current.get(k)))
    drift = bool(changed)
    if drift:
        logger.warning("CONFIG_DRIFT", f"CONFIG_DRIFT detected changed={changed} " "(running process keeps startup config; restart to apply)")
    return {"drift": drift, "changed": changed,
            "hash": _fingerprint(current)}
def start_drift_watchdog(validated_config: Dict, interval_seconds: int = 900):
    """Start a daemon thread that checks drift every interval_seconds."""
    snapshot_baseline(validated_config)
    def _loop():
        while True:
            time.sleep(max(60, int(interval_seconds)))
            try:
                check_drift()
            except Exception as exc:  # defensive: watchdog must never die loudly
                logger.warning("CONFIG_DRIFT", f"CONFIG_DRIFT watchdog error: {exc}")
    t = threading.Thread(target=_loop, daemon=True, name="config-drift")
    t.start()
    logger.info("CONFIG_DRIFT", f"CONFIG_DRIFT watchdog started (interval={interval_seconds}s)")
    return t
