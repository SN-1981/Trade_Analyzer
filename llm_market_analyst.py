#!/usr/bin/env python3
import os, json, math, time, logging, hashlib  # sweep: sys was unused
from datetime import datetime
from typing import Any, Dict, Optional
from state_io import atomic_write_json
from ist_clock import now_ist, IST
import llm_payload
import llm_self_scoring

_logger = logging.getLogger("sutrana.llm")

# Auto-load environment variables from .env
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    env_file = os.path.join(os.path.dirname(__file__), ".env")
    if os.path.exists(env_file):
        with open(env_file, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    k = k.strip()
                    v = v.strip().strip('"').strip("'")
                    if k not in os.environ:
                        os.environ[k] = v

DEFAULT_FREE_MODELS = [
    "google/gemini-2.0-flash-exp:free",
    "meta-llama/llama-3.3-70b-instruct:free",
    "qwen/qwen-2.5-72b-instruct:free",
    "mistralai/mistral-small-24b-instruct-2501:free",
    "deepseek/deepseek-r1:free",
    "google/gemini-flash-1.5-8b-exp:free"
]

USAGE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "llm_usage.json")
CACHE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "llm_commentary_cache.json")

def _get_disk_usage() -> dict:
    try:
        if os.path.exists(USAGE_FILE):
            with open(USAGE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError, ValueError) as _e:
        _logger.debug("llm_usage read skipped: %s", _e)
    return {}

def _record_disk_call(provider: str, model: str):
    try:
        today_str = now_ist().strftime("%Y-%m-%d")
        data = _get_disk_usage()
        if data.get("date") != today_str:
            # P4: the daily counters reset, a running 429 cooldown does not.
            data = {"date": today_str, "calls": {}, "total_calls": 0,
                    **({"cooldowns": data["cooldowns"]} if data.get("cooldowns") else {})}
        data["total_calls"] = data.get("total_calls", 0) + 1
        model_key = f"{provider}:{model}"
        data["calls"][model_key] = data["calls"].get(model_key, 0) + 1
        atomic_write_json(USAGE_FILE, data)
    except (OSError, TypeError, ValueError) as _e:
        _logger.debug("llm_usage write skipped: %s", _e)

# P4: HTTP 429 backoff. The runner builds a new analyst every interval, so the state is
# module-level, and mirrored into llm_usage.json so a mid-day restart honours it.
# {"provider:model": {"at": epoch_seconds, "until": epoch_seconds}}
_COOLDOWNS: Dict[str, Dict[str, float]] = {}
_DEFAULT_429_COOLDOWN_SEC = 1800.0
_MAX_429_COOLDOWN_SEC = 86400.0  # a bad Retry-After must not silence a provider for days

def _cooldown_seconds(retry_after: Any) -> float:
    """max(SUTRANA_LLM_429_COOLDOWN_SEC, Retry-After seconds), capped at one day."""
    try:
        floor = float(os.getenv("SUTRANA_LLM_429_COOLDOWN_SEC", "") or _DEFAULT_429_COOLDOWN_SEC)
    except ValueError:
        floor = _DEFAULT_429_COOLDOWN_SEC
    if not math.isfinite(floor):
        floor = _DEFAULT_429_COOLDOWN_SEC
    try:
        header = float(retry_after)
    except (TypeError, ValueError):  # absent, or the HTTP-date form
        header = 0.0
    if not math.isfinite(header):
        header = 0.0
    return min(max(floor, header, 0.0), _MAX_429_COOLDOWN_SEC)

def _disk_cooldowns() -> dict:
    stored = _get_disk_usage().get("cooldowns")
    return stored if isinstance(stored, dict) else {}

def _active_cooldown(key: str) -> Optional[Dict[str, float]]:
    """The cooldown still running for ``key``, else None. Never raises."""
    try:
        now = now_ist().timestamp()
        live = []
        for entry in (_COOLDOWNS.get(key), _disk_cooldowns().get(key)):
            try:
                if float(entry["until"]) > now:
                    live.append({"at": float(entry["at"]), "until": float(entry["until"])})
            except (TypeError, KeyError, ValueError):
                continue
        return max(live, key=lambda e: e["until"]) if live else None
    except Exception as _e:  # fail-soft: bookkeeping must never block a provider
        _logger.debug("llm cooldown read skipped: %s", _e)
        return None

def _set_cooldown(key: str, retry_after: Any = None) -> Optional[float]:
    """Start a cooldown for ``key``; returns its end (epoch seconds). Never raises."""
    try:
        now = now_ist().timestamp()
        entry = {"at": now, "until": now + _cooldown_seconds(retry_after)}
        _COOLDOWNS[key] = entry
    except Exception as _e:
        _logger.debug("llm cooldown not recorded: %s", _e)
        return None
    try:
        data = _get_disk_usage()
        kept = {}
        for k, v in _disk_cooldowns().items():
            try:
                if float(v["until"]) > now:
                    kept[k] = v
            except (TypeError, KeyError, ValueError):
                continue
        kept[key] = entry
        data["cooldowns"] = kept
        atomic_write_json(USAGE_FILE, data)
    except Exception as _e:  # in-memory cooldown still applies
        _logger.debug("llm cooldown write skipped: %s", _e)
    return entry["until"]

def _hhmm(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, IST).strftime("%H:%M")

def _append_to_daily_log(line: str):
    """Append a telemetry line to logs/YYYY/MM/YYYYMMDD/telemetry_YYYYMMDD.log.

    ENH-21: goes through the shared writer (honours LOGS_BASE_DIR, rotates by size)
    instead of a third hand-rolled path that hard-coded the repo's logs/ folder.
    """
    try:
        from telemetry_files import write_line
        if not write_line(line):
            _logger.debug("daily log append skipped")
    except ImportError as _e:  # pragma: no cover
        _logger.debug("daily log append skipped: %s", _e)


class LLMMarketAnalyst:
    def __init__(self, enabled=None, logger=None):
        if enabled is None:
            self.enabled = os.getenv("ENABLE_LLM_COMMENTARY", "false").lower() in ("true", "1", "yes")
        else:
            self.enabled = enabled
        self.logger = logger
        self.provider = os.getenv("LLM_PROVIDER", "openrouter").lower()
        self.openrouter_api_key = os.getenv("OPENROUTER_API_KEY", "")
        self.gemini_api_key = os.getenv("GEMINI_API_KEY", "")
        user_models = os.getenv("OPENROUTER_FREE_MODELS", "")
        if user_models.strip():
            self.model_waterfall = [m.strip() for m in user_models.split(",") if m.strip()]
        else:
            primary = os.getenv("OPENROUTER_MODEL", "google/gemini-2.0-flash-exp:free").strip()
            self.model_waterfall = [primary] + [m for m in DEFAULT_FREE_MODELS if m != primary]

    def _log(self, category: str, message: str, level: str = "INFO"):
        """Dispatches telemetry event to injected logger or writes directly to daily log archive.
        Protocol (2026-12-11): with an injected logger, emit ONLY through it —
        the runner's log_telemetry already prints the single timestamped line;
        a second bare print here produced duplicate `[CATEGORY]` lines."""
        if self.logger:
            try:
                self.logger(category, message, level=level)
                return
            except (TypeError, RuntimeError, ValueError) as _e:
                _logger.debug("injected logger failed: %s", _e)
        ist_str = now_ist().strftime("%Y-%m-%d %I:%M:%S %p IST")
        line = f"[{ist_str}] [{level.upper()}] [{category.upper()}] {message}"
        _logger.info(line)
        _append_to_daily_log(line)

    def _note_rate_limit(self, key: str, error: Exception) -> None:
        """P4: on HTTP 429, start a cooldown for this provider:model. Never raises."""
        try:
            if getattr(error, "code", None) != 429:
                return
            headers = getattr(error, "headers", None)
            until = _set_cooldown(key, headers.get("Retry-After") if headers else None)
            if until is not None:
                self._log("LLM_429_BACKOFF", f"{key} rate limited (HTTP 429); not retrying until {_hhmm(until)}.", level="INFO")
        except Exception as _e:
            _logger.debug("llm 429 bookkeeping skipped: %s", _e)

    def _query_openrouter_model(self, model_name, prompt):
        import urllib.request, urllib.error
        req_url = "https://openrouter.ai/api/v1/chat/completions"
        headers = {
            "Authorization": "Bearer " + self.openrouter_api_key,
            "Content-Type": "application/json",
            "HTTP-Referer": "http://localhost:8080",
            "X-Title": "Nifty Trading Protocol"
        }
        payload = {
            "model": model_name,
            "messages": [
                {"role": "system", "content": "You are the Senior Quantitative Desk Strategist. Provide 3 structured bullets: Options Stance, Heavyweight Cushion, and Capital Allocation. Never recalculate or alter numbers. Under 150 words."},
                {"role": "user", "content": prompt}
            ],
            "temperature": 0.2,
            "max_tokens": 600
        }
        req = urllib.request.Request(req_url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=12) as response:
                if response.status == 200:
                    data = json.loads(response.read().decode("utf-8"))
                    choices = data.get("choices", [])
                    if choices:
                        msg = choices[0].get("message", {})
                        content = msg.get("content") or msg.get("reasoning") or msg.get("reasoning_content") or ""
                        if isinstance(content, str) and content.strip():
                            _record_disk_call("openrouter", model_name)
                            return content.strip()
                    return None
        except Exception as e:
            self._log("LLM_OPENROUTER_FAIL", f"Model {model_name} failed: {e}", level="WARN")
            self._note_rate_limit(f"openrouter:{model_name}", e)
            return None

    def _query_gemini_model(self, model_name: str, prompt: str) -> Optional[str]:
        """Queries Google Gemini REST API directly with strict rate-limit and quota guards."""
        if not self.gemini_api_key:
            return None

        # Phase E: Read daily count from disk persistence
        today_str = now_ist().strftime("%Y-%m-%d")
        disk_usage = _get_disk_usage()
        daily_count = disk_usage.get("total_calls", 0) if disk_usage.get("date") == today_str else 0

        max_daily_limit = int(os.getenv("GEMINI_DAILY_LIMIT", "100"))
        if daily_count >= max_daily_limit:
            self._log("LLM_QUOTA", f"Daily safety threshold reached ({daily_count}/{max_daily_limit} calls). Cascading to OpenRouter.", level="WARN")
            return None

        # Cooldown guard: at least 4.0 seconds between consecutive calls to guarantee < 15 RPM
        now = time.time()
        last_call = getattr(self, "_gemini_last_call", 0)
        if (now - last_call) < 4.0:
            sleep_sec = round(4.0 - (now - last_call), 2)
            self._log("LLM_COOLDOWN", f"Pacing Gemini request: sleeping {sleep_sec}s (<15 RPM guard).", level="INFO")
            time.sleep(sleep_sec)
        self._gemini_last_call = time.time()

        import urllib.request, urllib.error
        req_url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={self.gemini_api_key}"
        headers = {"Content-Type": "application/json"}
        gen_cfg: Dict[str, Any] = {
            "temperature": 0.2,
            "maxOutputTokens": 4096,
        }
        if "2.5" in model_name or "3" in model_name:
            gen_cfg["thinkingConfig"] = {"thinkingBudget": 256}
        payload = {
            "system_instruction": {
                "parts": [{"text": "You are the Senior Quantitative Desk Strategist. Provide 3 structured bullets: Options Stance, Heavyweight Cushion, and Capital Allocation. Never recalculate or alter numbers. Under 150 words."}]
            },
            "contents": [
                {"parts": [{"text": prompt}]}
            ],
            "generationConfig": gen_cfg,
        }
        req = urllib.request.Request(req_url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=15) as response:
                if response.status == 200:
                    data = json.loads(response.read().decode("utf-8"))
                    candidates = data.get("candidates", [])
                    if candidates:
                        finish_reason = str(candidates[0].get("finishReason", ""))
                        parts = candidates[0].get("content", {}).get("parts", [])
                        text_chunks = [p["text"] for p in parts if isinstance(p, dict) and "text" in p and not p.get("thought")]
                        raw_text = "\n".join(text_chunks).strip() if text_chunks else (parts[0]["text"].strip() if parts and "text" in parts[0] else "")
                        cleaned = self._clean_and_validate_commentary(raw_text, finish_reason=finish_reason)
                        if cleaned:
                            self._gemini_last_call = time.time()
                            _record_disk_call("gemini", model_name)
                            return cleaned
                        self._log("LLM_TRUNCATED", f"Model {model_name} output rejected (truncated/too short: {len(raw_text.split())} words, finishReason={finish_reason}).", level="WARN")
                    return None
        except Exception as e:
            self._log("LLM_GEMINI_FAIL", f"Model {model_name} failed: {e}", level="WARN")
            self._note_rate_limit(f"gemini:{model_name}", e)
            return None

    @staticmethod
    def _clean_and_validate_commentary(raw_text: str, finish_reason: str = "") -> Optional[str]:
        """Strips <think>/preamble blocks and rejects mid-sentence truncated (<25 word) outputs."""
        import re as _re
        if not raw_text:
            return None
        cleaned = _re.sub(r"<think>.*?</think>", "", raw_text, flags=_re.DOTALL | _re.IGNORECASE).strip()
        cleaned = _re.sub(r"^(?:Here(?:'s| is) (?:a |the )?thinking process:.*?\n\n)", "", cleaned, flags=_re.DOTALL | _re.IGNORECASE).strip()
        words = cleaned.split()
        if len(words) < 25:
            return None
        if finish_reason == "MAX_TOKENS" and not cleaned.endswith((".", "!", ")", "`", "*")):
            return None
        return cleaned

    # SA-06 (15-Dec-2026): payload minimisation — the full ~35KB report (every
    # holding row, full ledger) was sent to third-party LLMs each interval.
    # Default: curated JSON from the interval KPIs (llm_payload.build_kpi_payload).
    # SUTRANA_LLM_PAYLOAD_MODE=markdown reverts to extraction from the report.
    @staticmethod
    def _payload_cap() -> int:
        """SUTRANA_LLM_PAYLOAD_MAX_CHARS (default 6000; 0 = legacy full report)."""
        try:
            return int(os.getenv("SUTRANA_LLM_PAYLOAD_MAX_CHARS", "6000"))
        except (TypeError, ValueError):
            return 6000

    def _minimize_llm_payload(self, report_md: str, kpis: Optional[Dict[str, Any]] = None) -> str:
        """SA-06: minimised LLM payload, budgeted in estimated tokens (cap/4). Never raises."""
        md = str(report_md or "")
        cap = self._payload_cap()
        if cap <= 0:
            return md
        budget = llm_payload.budget_tokens(cap)
        try:
            mode = os.getenv("SUTRANA_LLM_PAYLOAD_MODE", "kpi").strip().lower()
            if mode != "markdown" and kpis is not None:
                payload, cov, why = llm_payload.build_kpi_payload(kpis, budget)
                if payload is not None:
                    self._log_coverage("kpi", payload, md, budget, cov)
                    return payload
                self._log("LLM_PAYLOAD_GUARD", f"SA-06: KPI payload rejected ({why}); using report markdown.", level="WARN")
                if why.startswith("required section"):
                    return self._capped_report(md, budget)
            if llm_payload.est_tokens(md) <= budget:
                return md
            payload, cov = llm_payload.extract_markdown(md, budget)
            missing = llm_payload.missing_essentials(payload, md)
            if missing:
                self._log("LLM_PAYLOAD_GUARD", f"SA-06: minimised report lacks {', '.join(missing)}; sending capped full report.", level="WARN")
                return self._capped_report(md, budget)
            self._log_coverage("markdown", payload, md, budget, cov)
            return payload
        except Exception as _e:  # contract: commentary must never break the interval
            self._log("LLM_PAYLOAD_GUARD", f"SA-06: minimisation failed ({type(_e).__name__}: {_e}); sending capped full report.", level="WARN")
            return self._capped_report(md, budget)

    @staticmethod
    def _capped_report(md: str, budget: int) -> str:
        if llm_payload.est_tokens(md) <= budget:
            return md
        return llm_payload.cap_lines(md, budget) + "\n" + llm_payload.trailer([], "capped full report")

    def _log_coverage(self, mode, payload, md, budget, cov):
        def fmt(d):
            return ",".join(f"{k}:{v}" for k, v in d.items()) or "-"
        self._log("LLM_PAYLOAD_MINIMISED",
                  f"SA-06: LLM payload {len(md)} -> {len(payload)} chars | mode={mode} "
                  f"tokens~{llm_payload.est_tokens(payload)}/{budget} | kept={fmt(cov['kept'])} | dropped={fmt(cov['dropped'])}",
                  level="INFO")

    # P4a: identical inputs (flat market, repeated after-hours slices) reuse the last commentary.
    def _cache_key(self, payload: str, feedback: str, preamble: str = "") -> str:
        material = llm_payload.stable_form(payload + "\n" + feedback)
        if preamble:  # P8: a new grade must miss the cache. Outside stable_form, which strips clock times.
            material += "\n" + preamble
        material += f"|{self.provider}|{','.join(self.model_waterfall)}"
        return hashlib.sha256(material.encode("utf-8")).hexdigest()

    def _cache_get(self, key: str) -> Optional[Dict[str, Any]]:
        if os.getenv("SUTRANA_LLM_CACHE", "1").strip().lower() in ("0", "false", "no"):
            return None
        try:
            with open(CACHE_FILE, "r", encoding="utf-8") as f:
                entry = json.load(f)
            if entry.get("key") == key and entry.get("date") == now_ist().strftime("%Y-%m-%d") and entry.get("content"):
                return entry
        except (OSError, ValueError, AttributeError) as _e:
            _logger.debug("llm cache read skipped: %s", _e)
        return None

    def _cache_put(self, key: str, content: str, model: str, timestamp_str: str) -> None:
        try:
            atomic_write_json(CACHE_FILE, {"key": key, "date": now_ist().strftime("%Y-%m-%d"),
                                           "content": content, "model": model, "timestamp": timestamp_str})
        except (OSError, TypeError, ValueError) as _e:
            _logger.debug("llm cache write skipped: %s", _e)

    def synthesize_interval(self, report_md, timestamp_str, feedback_summary: Optional[str] = None,
                            kpis: Optional[Dict[str, Any]] = None, track_record: Optional[str] = None):
        start_time = time.time()
        # P8: set only when a provider answers this interval (not on a cache hit or the fallback).
        self.last_call_content: Optional[str] = None
        self.last_calibration_rules: list = []
        self.last_calibration_warning = ""
        if not self.enabled:
            self._log("LLM_STATUS", "ENABLE_LLM_COMMENTARY=false. Deterministic rule commentary active (0 tokens consumed).", level="INFO")
            return self._pure_python_fallback(timestamp_str)

        _payload = self._minimize_llm_payload(report_md, kpis)
        _feedback = str(feedback_summary or "")
        _cap = self._payload_cap()
        if _cap > 0 and _feedback:
            _feedback = llm_payload.cap_words(_feedback, llm_payload.budget_tokens(_cap))

        _preamble, _rules = self._calibration_preamble(track_record, kpis)
        _key = self._cache_key(_payload, _feedback, _preamble)
        _warning = llm_self_scoring.calibration_warning(track_record)
        _banner = f"**⚠️ {_warning}**\n" if _warning else ""
        _hit = self._cache_get(_key)
        if _hit:
            self.last_model_used = str(_hit.get("model"))
            self._log("LLM_CACHE_HIT", f"Inputs unchanged since {_hit.get('timestamp')}; reusing commentary (0 tokens).", level="INFO")
            self.last_calibration_warning = _warning
            return (f"\n\n### STRATEGIC DESK COMMENTARY ({timestamp_str})\n{_banner}{_hit['content']}\n"
                    f"* **Model Audit:** `{self.last_model_used}` (reused from {_hit.get('timestamp')}: inputs unchanged)\n")

        prompt = _preamble + "Review this verified " + timestamp_str + " market audit report:\n\n" + _payload + "\n\n"
        if _feedback:
            prompt += f"[INTER-INTERVAL ADAPTIVE RETROSPECTIVE & LEARNING FEEDBACK]:\n{_feedback}\n\n"
        prompt += "Provide 4 structured bullets: 1) Technical Directional Consensus (analyzing RSI, Bollinger Bands, Heikin-Ashi, and VWAP spread), 2) Options Greeks & Risk Stance (Delta neutrality, Theta decay rate in ₹/day, and Gamma acceleration risk), 3) Heavyweight Cushion, and 4) Capital & Tax Allocation. Under 180 words."
        if llm_self_scoring.enabled():  # asked from the first call, or there is never anything to grade
            prompt += llm_self_scoring.ASK_DIRECTION + (llm_self_scoring.ASK_CALIBRATION if _preamble else "")

        cooling_ends = []  # P4: providers skipped this interval
        attempted = False

        # 1. Direct Google Gemini Layer (if configured)
        if self.gemini_api_key and (self.provider in ("gemini", "hybrid") or not self.openrouter_api_key):
            gemini_model = os.getenv("GEMINI_MODEL", "gemini-2.0-flash").strip()
            cooling = _active_cooldown(f"gemini:{gemini_model}")
            if cooling:
                cooling_ends.append(cooling["until"])
                self._log("LLM_GEMINI_COOLDOWN", f"skipping until {_hhmm(cooling['until'])} (429 at {_hhmm(cooling['at'])})", level="INFO")
            else:
                self._log("LLM_QUERY", f"Querying Google AI Studio ({gemini_model}) for {timestamp_str}...", level="INFO")
                attempted = True
                content = self._query_gemini_model(gemini_model, prompt)
                if content:
                    elapsed = round(time.time() - start_time, 2)
                    words = len(content.split())
                    self.last_model_used = f"gemini:{gemini_model}"
                    self.last_call_content, self.last_calibration_rules = content, _rules
                    self.last_calibration_warning = _warning
                    self._cache_put(_key, content, self.last_model_used, timestamp_str)
                    self._log("LLM_SUCCESS", f"Provider: Google Gemini Direct | Model: {gemini_model} | Latency: {elapsed}s | Output: {words} words | 3-bullet commentary attached.", level="SUCCESS")
                    return f"\n\n### STRATEGIC DESK COMMENTARY ({timestamp_str})\n{_banner}{content}\n* **Model Audit:** `{self.last_model_used}`\n"
                else:
                    self._log("LLM_CASCADE", f"Google Gemini ({gemini_model}) failed or unavailable. Cascading to OpenRouter waterfall...", level="WARN")

        # 2. OpenRouter Multi-Model Waterfall
        if self.openrouter_api_key and self.provider in ("openrouter", "hybrid", "gemini"):
            candidates, skipped = [], []
            for model in self.model_waterfall:
                cooling = _active_cooldown(f"openrouter:{model}")
                if cooling:
                    skipped.append(cooling)
                else:
                    candidates.append(model)
            if skipped:
                soonest = min(skipped, key=lambda e: e["until"])
                cooling_ends.extend(e["until"] for e in skipped)
                self._log("LLM_OPENROUTER_COOLDOWN", f"skipping {len(skipped)}/{len(self.model_waterfall)} models; next retry {_hhmm(soonest['until'])} (429 at {_hhmm(soonest['at'])})", level="INFO")
            if candidates:
                self._log("LLM_CASCADE", f"Initiating OpenRouter Waterfall across {len(candidates)} candidate models for {timestamp_str}...", level="INFO")
            for idx, model in enumerate(candidates):
                attempted = True
                self._log("LLM_WATERFALL", f"Candidate {idx+1}/{len(candidates)}: Trying {model}...", level="INFO")
                content = self._query_openrouter_model(model, prompt)
                if content:
                    elapsed = round(time.time() - start_time, 2)
                    words = len(content.split())
                    self.last_model_used = f"openrouter:{model}"
                    self.last_call_content, self.last_calibration_rules = content, _rules
                    self.last_calibration_warning = _warning
                    self._cache_put(_key, content, self.last_model_used, timestamp_str)
                    self._log("LLM_SUCCESS", f"Provider: OpenRouter | Model: {model} | Latency: {elapsed}s | Output: {words} words | 3-bullet commentary attached.", level="SUCCESS")
                    return f"\n\n### STRATEGIC DESK COMMENTARY ({timestamp_str})\n{_banner}{content}\n* **Model Audit:** `{self.last_model_used}`\n"
                else:
                    self._log("LLM_WATERFALL", f"Candidate {model} failed. Cascading to next candidate in waterfall...", level="WARN")
                    time.sleep(0.5)

        self.last_model_used = "pure-python-fallback"
        if cooling_ends and not attempted:
            self._log("LLM_FALLBACK", f"All LLM providers cooling down after HTTP 429 (next retry {_hhmm(min(cooling_ends))}). Deterministic commentary (0 tokens).", level="INFO")
        else:
            self._log("LLM_FALLBACK", "All external LLM candidates exhausted or unconfigured. Engaging Pure Python Zero-Token fallback (0 tokens consumed, math intact).", level="WARN")
        return self._pure_python_fallback(timestamp_str) + f"* **Model Audit:** `{self.last_model_used}`\n"

    def _calibration_preamble(self, record: Optional[str], kpis: Optional[Dict[str, Any]]):
        """P8: (preamble, fired rules). ("", []) on no record, kill switch or any error."""
        if not record or not llm_self_scoring.enabled():
            return "", []
        try:
            k = kpis or {}
            line = str((k.get("learning_state") or {}).get("line") or "")
            healing = (k.get("inter_interval_feedback") or {}).get("self_healing") or {}
            escalated = [str(x) for x in healing.get("escalated_legs") or []]
            preamble = llm_self_scoring.build_preamble(record, line, escalated)
            if not preamble:
                self._log("LLM_PREAMBLE_SKIPPED", "SUTRANA_LLM_PREAMBLE_BUDGET too small for the calibration rules.", level="DEBUG")
                return "", []
            return preamble, llm_self_scoring.fired_rules(record, line, escalated)
        except Exception as _e:  # the interval keeps today's prompt
            _logger.debug("llm preamble skipped: %s", _e)
            return "", []

    def _pure_python_fallback(self, timestamp_str):
        self.last_model_used = "pure-python-fallback"
        return (
            "\n\n### STRATEGIC DESK COMMENTARY (" + timestamp_str + ")\n"
            "* **Token Consumption Guard:** Pure Python deterministic mode active. 0 LLM tokens consumed.\n"
            "* **Technical Directional Consensus:** Multi-indicator synthesis across RSI, Bollinger Bands, Heikin-Ashi candles, "
            "and VWAP provides grounded momentum direction, steering short strangle skews and volatility corridors.\n"
            "* **Options & Greeks Execution Stance:** Short strangle book operates in balanced Delta-neutral posture. "
            "Daily Theta harvest reliably accrues extrinsic decay while Gamma curvature remains suppressed in the safe OTM corridor, "
            "insulating capital against sudden delta blowouts.\n"
            "* **Structural Cushion Defense:** Heavyweight banking and energy pillars continue to provide positive point-cushioning, "
            "keeping the converted support floor defended into the session close.\n"
            "* **Capital & Tax Allocation:** All net figures reflect statutory deductions (31.20% F&O business tax and "
            "20.80% Section 111A STCG on equity delivery). Realized profits remain locked in the cash ledger.\n"
            "* **Model Audit:** `pure-python-fallback`\n"
        )

if __name__ == "__main__":
    analyst = LLMMarketAnalyst()
    print(analyst.synthesize_interval("Nifty 25,299.35, Bank Nifty 61,518.50", "04:30 PM"))
